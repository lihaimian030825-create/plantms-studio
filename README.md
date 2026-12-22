# PlantMS Studio 0.14.44

[KNOWN · HIGH] 面向植物小分子 LC–MS/MS 分析的 Windows 桌面应用源码审查版。可以从原始扫描、特征表和二级谱的对应关系出发，追踪每个候选物的证据。算法提出的候选仍需实验确认。

- [KNOWN · HIGH] [中文审查指南](REVIEW_GUIDE_ZH.md)列出保留时间、二级谱归属和候选证据的核对要点。
- [KNOWN · HIGH] [版本说明](docs/RELEASE_REVIEW.md)记录了本次快照的功能和已知限制。此公开版仅发布源码与随附参考资源，未附安装程序、个人样品、运行记录或账号凭据。
- [KNOWN · HIGH] 归档打包脚本使用环境变量 PLANTMS_KB_DIR 指定知识库目录，PLANTMS_INSTALL_DIR 可指定已安装程序的位置。这些脚本供审查已有构建流程，日常使用请从下方源码入口开始。
- [KNOWN · HIGH] [文件校验清单](REVIEW_MANIFEST.json)列出本次公开快照的文件与 SHA-256。旧版本的审查记录只适用于当时测试的构建。

## Start here

1. Read [REVIEW_GUIDE_ZH.md](REVIEW_GUIDE_ZH.md) for scope, reproducible checks and review questions.
2. Read [docs/RELEASE_REVIEW.md](docs/RELEASE_REVIEW.md) for recent changes and validation limits.
3. Inspect `app/plantms_agent/desktop_fluent_app.py`, `analysis_form.py` and `application/` for UI and orchestration.
4. Inspect `skill/scripts/run_group_ms_screening.py`, `review_group_evidence.py`, `reporting_contract.py` and `literature_screening_policy.py` for scientific checks.

This public snapshot contains source and review resources. The historical Windows installer is excluded.

## Run from source

Use a separate Python environment on Windows. Inspect `pyproject.toml` and `requirements.lock` before installing dependencies; the lock file reflects the original development environment and is not an assertion that every listed version is currently available everywhere.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e .
$env:PYTHONPATH = 'app'
python -m plantms_agent.desktop_launcher
```

Development-only dependencies include `pytest` and, for release builds, `PyInstaller`. Real WIFF conversion requires a separately configured converter. Instrument interfaces and optional structure tools are external dependencies.

## Data boundary

- Active bundled literature screening library: 403 source-checked rows.
- The public-library installer seeds 600 experimental reference spectra (342 positive, 258 negative).
- Row/spectrum counts are not counts of distinct chemical identities.
- Local private literature, user experiment data, runtime credentials, personal evidence databases and historical runs are excluded.
- Small files in `skill/tests/fixtures/` are synthetic test inputs, including the tiny mzML fixture.
- Legacy reference resources remain in source for audit; they are not all active screening records.

No new software license is granted by this review snapshot. Existing third-party notices and reference-source attribution remain applicable.
