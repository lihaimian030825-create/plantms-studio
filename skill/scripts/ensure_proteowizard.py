import argparse
from pathlib import Path
import re
import tarfile
import urllib.request


PWIZ_RELEASE_XML = "https://proteowizard.sourceforge.io/releases/bt83.xml"
PWIZ_BASE = "https://mc-tca-01.s3.us-west-2.amazonaws.com/ProteoWizard/bt83"


def download(url: str, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists() and out.stat().st_size > 10_000_000:
        print(f"Already downloaded: {out}")
        return

    def report(block: int, size: int, total: int) -> None:
        done = block * size
        if total and done // (25 * 1024 * 1024) != (done - size) // (25 * 1024 * 1024):
            print(f"Downloaded {done / 1024 / 1024:.1f}/{total / 1024 / 1024:.1f} MB")

    urllib.request.urlretrieve(url, out, reporthook=report)


def main() -> None:
    parser = argparse.ArgumentParser(description="Download/extract a local ProteoWizard bundle when msconvert.exe is missing.")
    parser.add_argument("--tools-dir", type=Path, default=Path.cwd() / "tools")
    parser.add_argument("--release-xml", default=PWIZ_RELEASE_XML)
    parser.add_argument("--base-url", default=PWIZ_BASE)
    args = parser.parse_args()

    tools = args.tools_dir
    if (tools / "msconvert.exe").exists() and (tools / "msaccess.exe").exists():
        print(f"ProteoWizard is ready: {tools}")
        return

    xml = urllib.request.urlopen(args.release_xml, timeout=30).read().decode("utf-8", "ignore")
    artifacts = re.findall(r"/guestAuth/app/rest/builds/id:(\d+)/artifacts/content/([^<]+)", xml)
    tar_artifact = next((item for item in artifacts if item[1].endswith(".tar.bz2")), None)
    if not tar_artifact:
        raise RuntimeError("Could not find ProteoWizard Windows x86_64 tar.bz2 artifact.")

    build_id, artifact = tar_artifact
    url = f"{args.base_url}/{build_id}/{artifact}"
    archive = tools / artifact
    download(url, archive)

    print(f"Extracting {archive} ...")
    with tarfile.open(archive, "r:bz2") as tf:
        tf.extractall(tools)

    if not (tools / "msconvert.exe").exists():
        raise RuntimeError("Extraction finished but msconvert.exe was not found.")
    print(f"ProteoWizard is ready: {tools}")


if __name__ == "__main__":
    main()
