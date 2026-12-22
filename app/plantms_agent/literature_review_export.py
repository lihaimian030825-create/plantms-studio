"""Offline, typed XLSX and escaped HTML review exports for screening results."""
from __future__ import annotations
import csv
import hashlib
import html
import json
import math
import re
import uuid
import zipfile
from .manual_decisions import read_decisions, decision_for
from .reporting_policy import annotate_reporting, is_retraceable, POLICY_VERSION
from pathlib import Path
from xml.sax.saxutils import escape

GROUP_SCREENING_STATUSES = {'group_ms1_two_fragment_screening_only',
                            'group_ms1_adaptive_fragment_screening_only'}


def fragment_support_label(row):
    return row.get('fragment_evidence_label') or '历史两碎片筛查'


def fragment_match_summary(row):
    return row.get('fragment_match_summary') or str(row.get('ms2_matched_count', '?')) + '/未记录'


def validate_adaptive_row(row):
    """Refuse corrupt new result contracts instead of exporting a false pass."""
    if row.get('screening_status') != 'group_ms1_adaptive_fragment_screening_only':
        return
    try:
        reported = int(row['reference_fragment_count'])
        matched = int(row['ms2_matched_count'])
        required = int(row['required_fragment_matches'])
        pairs = json.loads(row['ms2_pairs_json'])
        if not (reported >= 1 and required == min(2, reported) and required <= matched <= reported
                and len(pairs) == matched and row['fragment_match_summary'] == f'{matched}/{reported}'):
            raise ValueError('invalid_adaptive_fragment_counts')
        level = 'single_fragment_support' if reported == 1 else 'multiple_fragment_support'
        if row['fragment_evidence_level'] != level:
            raise ValueError('invalid_adaptive_fragment_evidence_label')
        if len({p['observed_mz'] for p in pairs}) != matched or len({p['reference_mz'] for p in pairs}) != matched:
            raise ValueError('duplicate_fragment_pairs')
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        raise ValueError('自适应碎片结果字段不一致，拒绝导出。') from exc

SUMMARY_FIELDS = [
    ('candidate_id', '候选 ID'), ('sample_name', '样品'), ('feature_id', 'Feature'),
    ('candidate_name', '候选名称'), ('rt_min', 'RT (min)'),
    ('precursor_mz', '样品前体 m/z'), ('reference_precursor_mz', '参考前体 m/z'),
    ('ms1_error_ppm', 'MS1 差值 (ppm)'), ('ms1_error_da', 'MS1 差值 (Da)'),
    ('ms2_matched_count', '独立匹配碎片数'), ('reference_fragment_count', '参考有效碎片数'),
    ('required_fragment_matches', '本条要求匹配数'), ('fragment_match_summary', '匹配数／参考有效数（非置信度）'),
    ('fragment_evidence_label', '碎片支持等级'), ('unmatched_reference_fragments', '参考未匹配碎片'),
    ('ms2_error_mean_abs_da', 'MS2 平均绝对差值 (Da)'),
    ('polarity', '样品极性'), ('reference_polarity', '参考极性'), ('adduct', '样品加合物'),
    ('reference_adduct', '参考加合物'), ('formula', '原文分子式'),
    ('match_source', '匹配来源'), ('evidence_review_status', '证据审核状态'),
    ('precursor_mass_role', '参考质量角色'), ('review_flags', '匹配疑点'),
    ('doi', 'DOI'), ('source_location', '原文定位'), ('library_version', '文献库版本'),
    ('manual_review_decision', '人工核对结论（填写）'), ('manual_review_note', '人工核对说明（填写）'),
]
SUMMARY_FIELDS[4]=('rt_min','算法特征 RT (min)')
SUMMARY_FIELDS += [(k,label) for k,label in [
    ('manual_review_updated_at','人工判断时间'),('manual_review_snapshot_sha256','人工判断快照SHA256'),
    ('ms2_rt_min','MS2采集 RT (min)'),('eic_apex_rt_min','实测EIC峰顶 RT (min)'),
    ('feature_rt_start_min','峰起始 RT (min)'),('feature_rt_end_min','峰终止 RT (min)'),
    ('quality_status','质量复核状态'),('quality_source','质量指标来源（非原厂Quality）'),
    ('eic_signal_to_noise','EIC信噪比'),('eic_points_above_10pct','有效峰点数'),
    ('ms2_supported_fragment_count','强度达到基峰1%的匹配碎片数'),
    ('minimum_matched_fragment_relative_intensity','最弱匹配碎片/基峰强度'),
    ('quality_flags','质量待核事项'),('ms2_collision_energy','MS2碰撞能（原文元数据）'),
    ('target_relation','目标类别依据状态'),('optical_review_status','光学支持状态'),
    ('optical_wavelength_nm','实测光学波长 nm'),('optical_peak_rt_min','光学峰 RT (min)'),
    ('optical_time_offset_min','声明的光学→MS偏移 min'),('optical_delta_rt_min','对齐后光学与MS差 min')]]
SUMMARY_FIELDS += [
    ('reporting_status','结果回查状态'),('reporting_reasons','未进入可回查表的原因'),
    ('annotation_status','名称依据状态（非确证）'),('competing_candidate_count','竞争结构或名称数'),
    ('exact_identity_confirmed','身份已确证'),('eic_apex_verified','峰顶已核验'),
    ('eic_local_max_rt_min','边界内最大点 RT（非已确认峰顶）'),
    ('eic_context_max_rt_min','邻域最大点 RT（仅检查邻峰）'),
    ('unverified_reported_apex_rt_min','旧结果越界峰顶（已停用）'),
    ('raw_file','原始文件完整路径'),('raw_file_sha256','原始文件SHA256'),
    ('raw_scan_file_sha256','配套扫描文件SHA256'),('mzml_file','本次转换文件'),
    ('traceability_status','原始来源追溯状态'),('ms2_scan_id','原始MS2扫描ID'),
    ('raw_sample_index','原始样品序号'),('raw_period','采集段'),('raw_cycle','MS2周期'),
    ('raw_experiment','MS2实验号'),('ms2_precursor_mz','MS2实测前体 m/z'),
    ('reporting_policy_version','回查规则版本')]
FRAGMENT_FIELDS = [('candidate_id', '候选 ID'), ('feature_id', 'Feature'), ('candidate_name', '候选名称'), ('pair_index', '碎片序号'), ('observed_mz', '样品碎片 m/z'), ('reference_mz', '参考碎片 m/z'), ('error_da', '差值 (Da)'), ('error_ppm', '差值 (ppm)'), ('doi', 'DOI'), ('source_location', '原文定位')]
SOURCE_FIELDS = [('candidate_id', '候选 ID'), ('reference_id', '证据 ID'), ('article_title', '论文题名'), ('journal', '期刊'), ('year', '年份'), ('doi', 'DOI'), ('reference_url', '文献链接'), ('pmcid', '全文 ID'), ('table_id', '表格 ID'), ('table_row_index', '来源行'), ('table_caption', '表格标题'), ('source_location', '原文定位'), ('source_precursor_raw', '前体原文'), ('source_fragments_raw', '碎片原文'), ('precursor_mass_role', '质量角色'), ('fragment_semantics', '碎片类型'), ('source_ionic_formula', '原文离子式（未当中性式）'), ('review_flags', '待核对事项'), ('reference_sha256', '库 SHA256'), ('xml_sha256', '原文 XML SHA256'), ('review_record_sha256', '审计记录 SHA256')]
NUMERIC = {'rt_min', 'precursor_mz', 'reference_precursor_mz', 'ms1_error_ppm', 'ms1_error_da', 'ms2_matched_count', 'reference_fragment_count', 'required_fragment_matches', 'ms2_error_mean_abs_da', 'pair_index', 'observed_mz', 'reference_mz', 'error_da', 'error_ppm', 'year'}
NUMERIC.update({'ms2_rt_min','eic_apex_rt_min','feature_rt_start_min','feature_rt_end_min','eic_signal_to_noise',
    'eic_points_above_10pct','ms2_supported_fragment_count','minimum_matched_fragment_relative_intensity',
    'optical_wavelength_nm','optical_peak_rt_min','optical_time_offset_min','optical_delta_rt_min'})
NUMERIC.update({'candidate_name_count','evidence_rows'})
NUMERIC.update({'competing_candidate_count','eic_local_max_rt_min','eic_context_max_rt_min',
    'unverified_reported_apex_rt_min','ms2_precursor_mz','raw_sample_index','raw_period','raw_cycle','raw_experiment'})


def column_name(number):
    result = ''
    while number:
        number, remainder = divmod(number - 1, 26)
        result = chr(65 + remainder) + result
    return result


def xml_text(value):
    return escape(re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', str(value)))


def sheet_xml(rows, fields):
    if len(rows) > 1_048_575:
        raise ValueError('Excel_row_limit_exceeded')
    parts = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><cols>']
    for index, (key, _) in enumerate(fields, 1):
        width = 42 if key in {'article_title', 'source_fragments_raw', 'table_caption', 'review_flags', 'manual_review_note'} else 24
        parts.append(f'<col min="{index}" max="{index}" width="{width}" customWidth="1"/>')
    parts.append('</cols><sheetData>')
    for row_number, row in enumerate([dict(fields), *rows], 1):
        parts.append(f'<row r="{row_number}" ht="{32 if row_number == 1 else 42}" customHeight="1">')
        for index, (key, _) in enumerate(fields, 1):
            value = row.get(key, '')
            cell = f'{column_name(index)}{row_number}'
            if row_number > 1 and key in NUMERIC and value not in ('', None):
                try:
                    number = float(value)
                    if not math.isfinite(number):
                        raise ValueError('non_finite_numeric_value')
                    style = 4 if key in {'year', 'pair_index', 'ms2_matched_count', 'reference_fragment_count', 'required_fragment_matches'} else 3
                    parts.append(f'<c r="{cell}" s="{style}"><v>{number!r}</v></c>')
                    continue
                except (TypeError, ValueError):
                    pass
            # Inline string, never a formula even if external text starts '='.
            parts.append(f'<c r="{cell}" s="{1 if row_number == 1 else 2}" t="inlineStr"><is><t xml:space="preserve">{xml_text(value or "")}</t></is></c>')
        parts.append('</row>')
    parts.append(f'</sheetData><autoFilter ref="A1:{column_name(len(fields))}{len(rows)+1}"/></worksheet>')
    return ''.join(parts)


def write_xlsx(path, sheets):
    ns = 'http://schemas.openxmlformats.org/'
    content = ['<Types xmlns="' + ns + 'package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>']
    workbook = ['<workbook xmlns="' + ns + 'spreadsheetml/2006/main" xmlns:r="' + ns + 'officeDocument/2006/relationships"><sheets>']
    rels = ['<Relationships xmlns="' + ns + 'package/2006/relationships">']
    with zipfile.ZipFile(path, 'x', zipfile.ZIP_DEFLATED) as archive:
        for index, (name, rows, fields) in enumerate(sheets, 1):
            archive.writestr(f'xl/worksheets/sheet{index}.xml', sheet_xml(rows, fields))
            workbook.append(f'<sheet name="{xml_text(name)}" sheetId="{index}" r:id="rId{index}"/>')
            rels.append(f'<Relationship Id="rId{index}" Type="{ns}officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{index}.xml"/>')
            content.append(f'<Override PartName="/xl/worksheets/sheet{index}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>')
        rels.append(f'<Relationship Id="rIdStyles" Type="{ns}officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>')
        archive.writestr('xl/_rels/workbook.xml.rels', ''.join(rels))
        archive.writestr('xl/workbook.xml', ''.join(workbook) + '</sheets></workbook>')
        archive.writestr('[Content_Types].xml', ''.join(content) + '</Types>')
        archive.writestr('_rels/.rels', f'<Relationships xmlns="{ns}package/2006/relationships"><Relationship Id="rId1" Type="{ns}officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        archive.writestr('xl/styles.xml', f'<styleSheet xmlns="{ns}spreadsheetml/2006/main"><numFmts count="1"><numFmt numFmtId="164" formatCode="0.00000000"/></numFmts><fonts count="2"><font><sz val="11"/><name val="Microsoft YaHei"/></font><font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Microsoft YaHei"/></font></fonts><fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF175C57"/><bgColor indexed="64"/></patternFill></fill></fills><borders count="1"><border/></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="5"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf><xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1"><alignment vertical="top"/></xf><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1"><alignment vertical="top"/></xf></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')


def export_review_package(input_csv, output_dir, *, sample_name='', manifest_path=None, decisions_path=None, expected_run_id=None):
    decisions={};decision_sha='';decision_snapshot=None
    if decisions_path is not None and Path(decisions_path).exists():
        decisions_path=Path(decisions_path)
        before=decisions_path.read_bytes()
        decisions=read_decisions(decisions_path,expected_run_id)
        if decisions_path.read_bytes()!=before:raise ValueError('人工判断正在变化，请完成保存后再导出。')
        decision_snapshot=json.loads(before.decode('utf-8'))
        decision_sha=hashlib.sha256(before).hexdigest()
    with input_csv.open(encoding='utf-8-sig', newline='') as handle:
        rows = list(csv.DictReader(handle))
    if any(row.get('screening_status') not in GROUP_SCREENING_STATUSES for row in rows):
        raise ValueError('此导出用于课题组快速筛查结果；旧完整分析结果请使用完整证据表。')
    rows.sort(key=lambda row: (-int(row['ms2_matched_count']), abs(float(row['ms1_error_ppm'])), float(row['ms2_error_mean_abs_da']), row.get('feature_id', ''), row.get('candidate_id', '')))
    fragments = []
    for row in rows:
        validate_adaptive_row(row)
        row['sample_name'] = sample_name
        saved=decision_for(decisions,row)
        row.update(manual_review_decision=saved.get('decision',''),manual_review_note=saved.get('note',''),
                   manual_review_updated_at=saved.get('updated_at',''),manual_review_snapshot_sha256=decision_sha)
        for index, pair in enumerate(json.loads(row['ms2_pairs_json']), 1):
            fragments.append({**{key: row.get(key, '') for key in ('candidate_id', 'feature_id', 'candidate_name', 'doi', 'source_location')}, **pair, 'pair_index': index})
    manifest = json.loads(manifest_path.read_text(encoding='utf-8')) if manifest_path and manifest_path.is_file() else {}
    for row in rows:
        try:
            apex,start,end=(float(row[k]) for k in ('eic_apex_rt_min','feature_rt_start_min','feature_rt_end_min'))
        except (TypeError,ValueError,KeyError):continue
        if not start<=apex<=end:
            row.update(unverified_reported_apex_rt_min=row['eic_apex_rt_min'],
                       eic_apex_rt_min='',eic_apex_verified='no')
            row['quality_flags']=(row.get('quality_flags','')+';legacy_out_of_boundary_apex_suppressed').strip(';')
            if row.get('quality_status')=='pass':row['quality_status']='review'
    annotate_reporting(rows)
    retraceable=[r for r in rows if is_retraceable(r)]
    scope = manifest.get('data_scope') or {}
    partial = bool(scope.get('partial_data'))
    if any(row.get('analysis_data_scope') == 'partial_data_screening' for row in rows) and not partial:
        raise ValueError('部分数据结果缺少排除清单，拒绝导出为完整结果。')
    context = [{'item': '结果性质', 'value': 'MS1 + 至少两个独立 MS2 碎片筛查候选；非结构确证。'}, {'item': '样品', 'value': sample_name}, {'item': 'MS1 差值定义', 'value': '(样品质量-参考报告质量)/参考报告质量 × 1000000；不是自动计算的理论质量误差。'}, {'item': '分析规则', 'value': json.dumps(manifest.get('rule', {}), ensure_ascii=False)}, {'item': '候选数', 'value': str(len(rows))}, {'item': '来源库版本与哈希', 'value': json.dumps([{key: source.get(key) for key in ('kind', 'path', 'sha256', 'input_rows', 'usable_rows')} for source in manifest.get('sources', [])], ensure_ascii=False)}, {'item': '结果 CSV SHA256', 'value': hashlib.sha256(input_csv.read_bytes()).hexdigest()}]
    context[0]['value'] = '自适应 MS1/MS2 筛查：参考1个有效碎片需匹配1个，参考≥2个需至少匹配2个；单碎片支持单独标注，匹配比例不是置信度；非结构确证。'
    context.append({'item':'人工判断快照','value':decision_sha or '本次没有已保存的人工判断'})
    context.extend([{'item':'可回查候选数','value':str(len(retraceable))},
        {'item':'回查规则版本','value':POLICY_VERSION},
        {'item':'名称说明','value':'可回查仅表示峰、MS2关联及来源通过软件复核。名称仍为暂定或竞争候选，人工接受不自动等于标准品确证。'},
        {'item':'RT说明','value':'已核验峰顶只在当前峰边界内计算；局部最大点、邻域最大点和旧越界时间分别列出，不能互相替代。历史结果须重新核验后才能进入可回查表。'}])
    if partial:
        context.insert(0, {'item': '数据完整性', 'value': '部分数据分析；未命中不能解释为不存在。' + json.dumps(scope, ensure_ascii=False)})
    output_dir.mkdir(parents=True, exist_ok=True)
    workbook = output_dir / '文献核对.xlsx'
    report = output_dir / '文献核对.html'
    feature_source=manifest_path.parent/'all_detected_features.csv' if manifest_path else None
    companion_path=output_dir/'全部检出峰与未匹配原因.zip' if feature_source and feature_source.is_file() else None
    if workbook.exists() or report.exists() or (companion_path and companion_path.exists()):
        raise FileExistsError('目标目录已有核对文件；请选择新的目录，避免覆盖人工核对内容。')
    temporary = output_dir / ('.review-' + uuid.uuid4().hex + '.tmp')
    companion_tmp=temporary.with_suffix('.zip.tmp')
    owned_report = False
    owned_workbook=owned_companion=False
    try:
        summary_fields = SUMMARY_FIELDS + ([('analysis_data_scope', '数据范围'), ('excluded_scan_count', '排除谱数'), ('excluded_cycle_count', '排除周期数')] if partial else [])
        sheets = [('可回查候选',retraceable,summary_fields),('候选汇总', rows, summary_fields), ('逐碎片匹配', fragments, FRAGMENT_FIELDS), ('文献来源与疑点', rows, SOURCE_FIELDS), ('参数与版本', context, [('item', '项目'), ('value', '记录')])]
        if decision_snapshot is not None:
            history=[{**h,'feature_id':v.get('feature_id',''),'candidate_id':v.get('candidate_id','')}
                     for v in decisions.values() for h in (v.get('history') or [v])]
            sheets.append(('人工判断历史',history,[('feature_id','Feature'),('candidate_id','候选 ID'),('decision','判断'),('updated_at','时间'),('note','说明')]))
        grouped={}
        for row in rows:
            fid=row['feature_id']
            if fid not in grouped:grouped[fid]={'feature_id':fid,'rt_min':row.get('rt_min',''),'precursor_mz':row.get('precursor_mz',''),'names':set(),'evidence_rows':0}
            grouped[fid]['names'].add(row['candidate_name']);grouped[fid]['evidence_rows']+=1
        feature_rows=[dict(feature_id=g['feature_id'],rt_min=g['rt_min'],precursor_mz=g['precursor_mz'],candidate_names='; '.join(sorted(g['names'])),candidate_name_count=len(g['names']),evidence_rows=g['evidence_rows']) for g in grouped.values()]
        sheets.append(('按峰汇总',feature_rows,[('feature_id','Feature'),('rt_min','算法特征 RT (min)'),('precursor_mz','实测前体 m/z'),('candidate_names','竞争候选名称（非确证）'),('candidate_name_count','不同候选名称数'),('evidence_rows','来源证据条数')]))
        if any(r.get('quality_status') for r in rows):
            sheets.append(('质量合格候选',[r for r in rows if r.get('quality_status')=='pass'],summary_fields))
            sheets.append(('质量待核候选',[r for r in rows if r.get('quality_status')!='pass'],summary_fields))
        sheets.append(('质量未通过',[r for r in rows if r.get('quality_status')=='fail'],summary_fields))
        if manifest.get('target_classes') not in {None,'','all'}:
            sheets.append(('目标名称线索待核',[r for r in rows if r.get('target_relation')=='target_reference_name_hint_review'],summary_fields))
            sheets.append(('其他类别或类别待核',[r for r in rows if r.get('target_relation')!='target_reference_name_hint_review'],summary_fields))
        if partial:
            exclusion_path = manifest_path.parent / 'excluded_scans.csv'
            with exclusion_path.open(encoding='utf-8-sig', newline='') as handle:
                exclusions = list(csv.DictReader(handle))
            if len(exclusions) != scope['excluded_spectra']:
                raise ValueError('排除扫描清单数量不一致')
            sheets.append(('排除扫描', exclusions, [('native_id', '原始扫描ID'), ('ms_level', 'MS级别'), ('rt_min', '时间min'), ('cycle', '采集周期'), ('reason', '排除原因')]))
        write_xlsx(temporary, sheets)
        with zipfile.ZipFile(temporary) as archive:
            if archive.testzip() is not None:
                raise ValueError('xlsx_zip_verification_failed')
        if companion_path:
            with zipfile.ZipFile(companion_tmp,'x',zipfile.ZIP_DEFLATED) as archive:
                archive.write(feature_source,'全部检出峰.csv')
                optical=manifest.get('optical_review') or {}
                if optical.get('status')=='reviewed':
                    possible=[manifest_path.parent/'optical_channels.csv',Path(optical.get('source',''))]
                    actual=next((p for p in possible if p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest()==optical.get('sha256')),None)
                    if actual:
                        archive.write(actual,'实测光学通道.csv')
                        archive.writestr('光学来源与复核.json',json.dumps(optical,ensure_ascii=False,indent=2))
        sections = ['<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>文献核对</title><style>body{font:16px sans-serif;max-width:1200px;margin:30px auto;line-height:1.6}details{border:1px solid #ddd;padding:12px;margin:12px 0}pre{white-space:pre-wrap;overflow-wrap:anywhere}table{border-collapse:collapse}td,th{padding:8px;border:1px solid #ddd}</style><h1>文献核对</h1><p>筛查候选，非结构确证。MS1 差值相对于参考报告值。</p>']
        sections.append('<p>'+html.escape('人工判断快照：'+(decision_sha or '本任务无已保存人工判断'))+'</p>')
        sections.append('<p>'+html.escape(f'可回查候选 {len(retraceable)} 条；完整数值候选 {len(rows)} 条。名称均非自动确证。')+'</p>')
        for heading,subset in [('可回查候选',retraceable),('待核或未通过',[r for r in rows if not is_retraceable(r)])]:
            sections.append('<h2>'+heading+'</h2><table><tr><th>Feature</th><th>暂定名称</th><th>原始文件</th><th>算法RT</th><th>核验峰顶</th><th>MS2 RT</th><th>原始MS2扫描</th><th>状态与原因</th></tr>')
            for row in subset:
                cells=[row.get(k,'') for k in ('feature_id','candidate_name','raw_file','rt_min','eic_apex_rt_min','ms2_rt_min','ms2_scan_id')]
                cells.append(row.get('reporting_reasons') or row.get('annotation_status',''))
                sections.append('<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in cells)+'</tr>')
            sections.append('</table>')
        if partial:
            sections.append('<p><strong>部分数据分析：排除了异常采集周期。未命中不能解释为不存在。</strong></p><pre>' + html.escape(json.dumps(scope, ensure_ascii=False, indent=2)) + '</pre>')
        for row in rows:
            sections.append('<p>'+html.escape('人工判断：'+(row.get('manual_review_decision') or '未处理')+'；说明：'+row.get('manual_review_note',''))+'</p>')
            sections.append('<details><summary>' + html.escape(f'{row["feature_id"]} — {row["candidate_name"]}：匹配 {fragment_match_summary(row)}，{fragment_support_label(row)}（非置信度）；MS1 {row["ms1_error_ppm"]} ppm') + '</summary>')
            sections.append('<p>' + html.escape('参考未匹配碎片：' + str(row.get('unmatched_reference_fragments') or '无／历史结果未记录')) + '</p>')
            if row.get('doi'):
                url = 'https://doi.org/' + row['doi']
                sections.append('<p><a href="' + html.escape(url, quote=True) + '">打开文献 DOI</a></p>')
            sections.append('<pre>' + html.escape('\n'.join(f'{label}：{row.get(key) or "未报告"}' for key, label in SOURCE_FIELDS)) + '</pre>')
            sections.append('<pre>'+html.escape('\n'.join(f'{label}：{row.get(key) or "未报告"}' for key,label in summary_fields))+'</pre>')
            sections.append('<pre>' + html.escape(row.get('matched_fragments', '')) + '</pre></details>')
        sections.append('</html>')
        with report.open('x', encoding='utf-8') as handle:
            owned_report = True
            handle.write(''.join(sections))
        # Windows rename refuses an existing target; do not replace human notes.
        temporary.rename(workbook)
        owned_workbook=True
        if companion_path:
            companion_tmp.rename(companion_path)
            owned_companion=True
    except Exception:
        if owned_report:
            report.unlink(missing_ok=True)
        if owned_workbook:workbook.unlink(missing_ok=True)
        if owned_companion:companion_path.unlink(missing_ok=True)
        raise
    finally:
        temporary.unlink(missing_ok=True)
        companion_tmp.unlink(missing_ok=True)
    return {'workbook': str(workbook), 'report': str(report), 'candidate_rows': len(rows), 'fragment_rows': len(fragments),
            'retraceable_candidate_rows':len(retraceable),
            'all_detected_features_archive':str(companion_path) if companion_path else ''}
