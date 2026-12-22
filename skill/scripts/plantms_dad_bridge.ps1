param(
    [Parameter(Mandatory = $true)][string]$RequestPath,
    [Parameter(Mandatory = $true)][string]$ResponsePath
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

function Write-BridgeResponse([hashtable]$Payload) {
    $Payload.protocol = 'plantms.dad.bridge/v1'
    $Payload.bridge = 'PlantMS-DAD-Bridge'
    $Payload.process_bitness = [IntPtr]::Size * 8
    $Payload.gui_automation_used = $false
    $Payload.finished_at_utc = [DateTime]::UtcNow.ToString('o')
    $parent = Split-Path -Parent $ResponsePath
    if ($parent) { [IO.Directory]::CreateDirectory($parent) | Out-Null }
    $json = $Payload | ConvertTo-Json -Depth 12
    [IO.File]::WriteAllText($ResponsePath, $json, (New-Object Text.UTF8Encoding($false)))
}

$response = @{
    status = 'blocked_bridge_failure'
    request_path = $RequestPath
    response_path = $ResponsePath
}

try {
    if ([IntPtr]::Size -ne 4) {
        throw 'PlantMS-DAD-Bridge must run in a 32-bit process'
    }
    if (-not (Test-Path -LiteralPath $RequestPath -PathType Leaf)) {
        throw 'Bridge request JSON was not found'
    }
    $request = Get-Content -LiteralPath $RequestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($request.protocol -ne 'plantms.dad.bridge/v1') {
        throw 'Unsupported DAD bridge protocol'
    }
    if ($request.operation -notin @('probe', 'extract')) {
        throw 'Unsupported DAD bridge operation'
    }
    if (-not (Test-Path -LiteralPath $request.interop_dll -PathType Leaf)) {
        throw 'Interop.ExploreDataObjects.dll is missing'
    }
    if (-not (Test-Path -LiteralPath $request.raw_wiff -PathType Leaf)) {
        throw 'WIFF input is missing'
    }

    # Prevent a broken Analyst registration from opening Windows Installer UI.
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class PlantMSMsiUi {
  [DllImport("msi.dll")]
  public static extern uint MsiSetInternalUI(uint level, IntPtr window);
}
'@
    [void][PlantMSMsiUi]::MsiSetInternalUI(2, [IntPtr]::Zero)
    [Reflection.Assembly]::LoadFrom([string]$request.interop_dll) | Out-Null

    $wiff = New-Object -ComObject Analyst.FMANWiffFile
    $wiff.OpenWiffFile([string]$request.raw_wiff)
    try {
        [int]$sampleNumber = [int]$request.sample_number
        [int]$sampleCount = $wiff.GetActualNumberOfSamples()
        if ($sampleNumber -lt 1 -or $sampleNumber -gt $sampleCount) {
            throw "Requested sample $sampleNumber is outside 1..$sampleCount"
        }
        [int]$deviceId = 0
        $wiff.GetDADDeviceID($sampleNumber, [ref]$deviceId)
        [int16]$operatingMode = 0
        $wiff.GetDADOperatingMode($sampleNumber, $deviceId, [ref]$operatingMode)
        [single]$rangeStart = 0
        [single]$rangeEnd = 0
        [single]$rangeStep = 0
        $wiff.GetWaveLengthRange($sampleNumber, $deviceId, [ref]$rangeStart, [ref]$rangeEnd, [ref]$rangeStep)
        [int]$dadScanCount = 0
        $wiff.GetNumberOfDADScans($sampleNumber, $deviceId, [ref]$dadScanCount)
        [int]$cycleCount = $wiff.GetActualNumberOfCycles($sampleNumber, 0)

        $metadata = @{
            sample_count = $sampleCount
            sample_number = $sampleNumber
            device_id = $deviceId
            operating_mode = [int]$operatingMode
            dad_scan_count = $dadScanCount
            ms_cycle_count = $cycleCount
            wavelength_start_nm = [double]$rangeStart
            wavelength_end_nm = [double]$rangeEnd
            wavelength_step_nm = [double]$rangeStep
        }
        $response.metadata = $metadata
        if ($dadScanCount -le 0) {
            $response.status = 'blocked_no_dad_channel'
            $response.block_reason = 'The selected WIFF sample contains no DAD/PDA scans'
            Write-BridgeResponse $response
            exit 2
        }
        if ($rangeEnd -le $rangeStart) {
            $response.status = 'blocked_invalid_wavelength_metadata'
            $response.block_reason = 'Analyst returned an invalid DAD/PDA wavelength range'
            Write-BridgeResponse $response
            exit 2
        }

        $traceResults = @()
        $requested = @($request.traces)
        foreach ($trace in $requested) {
            [double]$wavelength = [double]$trace.wavelength_nm
            [double]$startNm = [double]$trace.range_start_nm
            [double]$endNm = [double]$trace.range_end_nm
            $row = @{
                wavelength_nm = $wavelength
                range_start_nm = $startNm
                range_end_nm = $endNm
                trace_file = [string]$trace.trace_file
                status = 'blocked_wavelength_unavailable'
                point_count = 0
                all_data_available = 0
            }
            if ($startNm -lt $rangeStart -or $endNm -gt $rangeEnd) {
                $row.reason = 'Requested wavelength window is outside the real detector range'
                $traceResults += $row
                continue
            }
            if ($request.operation -eq 'probe') {
                $row.status = 'available_in_detector_range'
                $traceResults += $row
                continue
            }
            $traceParent = Split-Path -Parent ([string]$trace.trace_file)
            if ($traceParent) { [IO.Directory]::CreateDirectory($traceParent) | Out-Null }
            Remove-Item -LiteralPath ([string]$trace.trace_file) -Force -ErrorAction SilentlyContinue
            $chrom = New-Object -ComObject Analyst.FMANChromData
            [int]$allDataAvailable = 0
            $wiff.GetDADXWC(
                $sampleNumber, $deviceId, [int]$operatingMode, 0, $cycleCount,
                $startNm, $endNm, 0.0, $chrom, [ref]$allDataAvailable
            )
            [int]$pointCount = $chrom.GetNumberOfDataPoints()
            # SaveToTextFile drops nonpositive optical points in this vendor API.
            # Read the complete native array instead; never fill or interpolate gaps.
            $writer = New-Object IO.StreamWriter([string]$trace.trace_file, $false, (New-Object Text.UTF8Encoding($false)))
            try {
                # This COM interface uses one-based point indices (1..count).
                for ($pointIndex = 1; $pointIndex -le $pointCount; $pointIndex++) {
                    [double]$x = $chrom.GetXValueInMin($pointIndex)
                    [double]$y = $chrom.GetDataPointYValue($pointIndex)
                    if ([double]::IsNaN($x) -or [double]::IsInfinity($x) -or [double]::IsNaN($y) -or [double]::IsInfinity($y)) {
                        throw 'Nonfinite optical point returned by vendor API'
                    }
                    $writer.WriteLine([string]::Format([Globalization.CultureInfo]::InvariantCulture, "{0:R}`t{1:R}", $x, $y))
                }
            } finally { $writer.Dispose() }
            $row.point_count = $pointCount
            $row.time_unit = 'min'
            $row.point_index_base = 1
            $row.export_method = 'native_point_iteration_no_suppression'
            $row.all_data_available = $allDataAvailable
            if ($pointCount -gt 0 -and (Test-Path -LiteralPath ([string]$trace.trace_file) -PathType Leaf)) {
                $row.status = 'exported_vendor_trace'
            } else {
                $row.status = 'blocked_empty_vendor_trace'
                $row.reason = 'Analyst returned no chromatogram points for this wavelength'
            }
            $traceResults += $row
        }

        $response.traces = $traceResults
        $usable = @($traceResults | Where-Object { $_.status -in @('available_in_detector_range', 'exported_vendor_trace') }).Count
        if ($usable -eq $traceResults.Count -and $usable -gt 0) {
            $response.status = if ($request.operation -eq 'probe') { 'complete_dad_probe' } else { 'complete_dad_extract' }
        } elseif ($usable -gt 0) {
            $response.status = 'usable_partial_dad_extract'
        } else {
            $response.status = 'blocked_wavelength_unavailable'
            $response.block_reason = 'None of the requested wavelengths is available'
        }
    } finally {
        $wiff.CloseWiffFile()
    }
} catch {
    $response.status = 'blocked_analyst_com_or_license'
    $response.block_reason = $_.Exception.Message
    $response.exception_type = $_.Exception.GetType().FullName
    $response.hresult = ('0x{0:X8}' -f ($_.Exception.HResult -band 0xffffffffL))
}

Write-BridgeResponse $response
if ($response.status -in @('complete_dad_probe', 'complete_dad_extract')) { exit 0 }
exit 2
