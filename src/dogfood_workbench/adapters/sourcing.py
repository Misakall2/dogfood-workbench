"""Real online public material researcher and downloader (GitHub + Zenodo).

Strict truthfulness guarantees:
- Queries real public APIs (GitHub Repositories API, Zenodo Open Science Records API).
- Downloads genuine files with verifiable HTTPS origin URLs, licenses, and SHA-256 hashes.
- Never synthesizes or fabricates fake datasets, CSVs, logs, or sources.
"""

from __future__ import annotations

import logging
import re
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
from pydantic import BaseModel, Field

from dogfood_workbench.ai.base import AIProvider
from dogfood_workbench.domain.models import SourceEntry, SourceFileRecord
from dogfood_workbench.domain.state_machine import WorkbenchError
from dogfood_workbench.storage.atomic_fs import atomic_write_text, sha256_file

logger = logging.getLogger(__name__)
USER_AGENT = "dogfood-workbench/0.1 (+https://local.workbench)"

# Curated domain/subdomain search keywords so online search works even in manual AI mode
SUBDOMAIN_KEYWORDS: dict[str, list[str]] = {
    "交通网络建模": ["sumo traffic simulation net.xml rou.xml", "gtfs transit network stops csv"],
    "数字集成电路设计": ["verilog rtl alu uart fifo testbench", "systemverilog digital ic rtl"],
    "EDA 工具链": ["openlane yosys verilog rtl config", "yosys synthesis verilog flow"],
    "RTL 综合与优化": ["verilog uart spi fifo rtl synthesis", "systemverilog rtl design testbench"],
    "形式验证与语义分析": ["symbiyosys formal verification sby verilog", "formal verification systemverilog sby"],
    "复杂度分析": ["graph shortest path benchmark dataset csv", "algorithm benchmark network dataset"],
    "竞赛编程": ["competitive programming testcases cpp solutions", "algorithm problem testdata cpp"],
    "算法设计与分析": ["graph network routing dataset csv", "openflights airline routes csv dataset"],
    "字符串算法": ["unicode confusables string matching dataset", "text indexing suffix array benchmark"],
    "云资源管理": ["kubernetes cluster workload trace csv", "cloud vm scheduling trace csv"],
    "测试数据生成": ["fuzzing corpus test data generator", "property based testing benchmark"],
    "图像分割与目标检测": ["cell nuclei microscopy segmentation tiff png", "bioimage segmentation dataset"],
    "生物图像分析": ["fluorescence microscopy cell tracking tiff", "bioimage cell analysis dataset"],
    "图像预处理": ["microscopy image denoising preprocessing tiff", "biomedical image calibration dataset"],
    "空间转录组学": ["spatial transcriptomics visium expression csv h5ad", "merfish spatial gene expression csv"],
    "空间域识别": ["spatial domain identification transcriptomics visium h5ad csv", "spagcn stagate spatial domain dataset"],
    "空间聚类分析": ["spatial clustering transcriptomics coordinates expression csv", "spatial transcriptomics clustering benchmark"],
    "单细胞数据分析": ["single cell rna seq counts csv h5ad scanpy", "scrna seq pbmc expression matrix dataset"],
    "结构生物信息学": ["protein structure pdb mmcif bioinformatics benchmark", "structural bioinformatics pdb dataset python"],
    "蛋白质构象系综": ["protein conformational ensemble pdb trajectory mdanalysis", "protein ensemble structural coordinates pdb"],
    "计算结构生物学": ["computational structural biology pdb cif rmsd benchmark", "protein folding structure analysis pdb dataset"],
    "细胞追踪": ["cell tracking microscopy trajectories csv tiff", "cell tracking challenge fluorescence dataset"],
    "谱系追踪": ["cell lineage tracing tracking tree csv microscopy", "single cell lineage tree benchmark dataset"],
    "细胞分割": ["cell nuclei segmentation microscopy dataset", "cellpose nuclei mask dataset"],
    "单细胞空间分析": ["single cell rna seq spatial expression csv", "scanpy spatial transcriptomics dataset"],
    "操作风险管理": ["operational risk banking loss dataset csv", "basel risk management dataset"],
    "金融文档信息抽取": ["financial filing xbrl sec dataset json", "financial report parsing dataset"],
}

# Pure documentation / paper extensions that alone are NOT sufficient as executable/data project inputs
DOC_ONLY_EXTS = {".md", ".txt", ".rst", ".pdf", ".html", ".htm", ".xhtml"}

SUBSTANTIVE_DATA_OR_CODE_EXTS = {
    ".csv",
    ".tsv",
    ".json",
    ".jsonl",
    ".xml",
    ".yaml",
    ".yml",
    ".toml",
    ".sv",
    ".v",
    ".vh",
    ".vhd",
    ".scala",
    ".sby",
    ".py",
    ".c",
    ".h",
    ".cpp",
    ".cc",
    ".rs",
    ".sql",
    ".dat",
    ".cfg",
    ".ini",
    ".ys",
    ".sdc",
    ".sh",
    ".fasta",
    ".fa",
    ".gff",
    ".bed",
    ".vcf",
    ".tif",
    ".tiff",
    ".png",
    ".jpg",
    ".jpeg",
    ".h5",
    ".h5ad",
    ".mtx",
    ".pdb",
    ".cif",
    ".mmcif",
    ".gro",
    ".mol2",
    ".sdf",
    ".npz",
    ".npy",
    ".zip",
}

ALLOWED_TEXT_DATA_EXTS = SUBSTANTIVE_DATA_OR_CODE_EXTS | {".md", ".txt", ".log"}

SKIP_FILENAMES = {
    ".gitignore",
    ".gitattributes",
    ".editorconfig",
    ".prettierrc",
    "license",
    "license.md",
    "license.txt",
    "code_of_conduct.md",
    "contributing.md",
    "security.md",
}


class PublicFileCandidate(BaseModel):
    name: str
    download_url: str
    size_bytes: int = 0


class PublicSourceCandidate(BaseModel):
    provider: str  # github | zenodo
    title: str
    description: str = ""
    origin_url: str
    version_or_release: str = ""
    license: str = ""
    score_hint: int = 0
    files: list[PublicFileCandidate] = Field(default_factory=list)


HttpGetFn = Callable[[str, dict[str, Any] | None], httpx.Response]


def _default_http_get(url: str, params: dict[str, Any] | None = None) -> httpx.Response:
    with httpx.Client(
        timeout=20.0,
        follow_redirects=True,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    ) as client:
        return client.get(url, params=params)


def build_search_queries(
    *,
    domain: str,
    subdomain: str,
    title: str = "",
    reference_id: str = "",
    custom_query: str = "",
    ai_provider: AIProvider | None = None,
) -> list[str]:
    if custom_query.strip():
        return [custom_query.strip()]

    queries: list[str] = []
    if subdomain in SUBDOMAIN_KEYWORDS:
        queries.extend(SUBDOMAIN_KEYWORDS[subdomain])

    # Extract English tokens from reference_id and title
    ascii_tokens = re.findall(r"[A-Za-z][A-Za-z0-9]{2,}", f"{reference_id} {title}")
    stop = {"engineering", "computing", "math", "business", "finance", "instance", "test", "cn", "v1", "v2"}
    useful = [t.lower() for t in ascii_tokens if t.lower() not in stop]
    if useful:
        queries.append(" ".join(dict.fromkeys(useful[:5])))

    if not queries:
        queries.append(f"{subdomain or domain} open dataset".strip())

    # Deduplicate preserving order
    return list(dict.fromkeys(q for q in queries if q.strip()))[:3]


class PublicMaterialSourcer:
    """Searches real public sources (GitHub + Zenodo) and downloads genuine files."""

    def __init__(self, http_get: HttpGetFn = _default_http_get) -> None:
        self.http_get = http_get

    def _search_github(self, query: str, limit: int = 4) -> list[PublicSourceCandidate]:
        resp = self.http_get(
            "https://api.github.com/search/repositories",
            {"q": query, "sort": "stars", "order": "desc", "per_page": str(limit)},
        )
        if resp.status_code != 200:
            return []
        items = resp.json().get("items") or []
        results: list[PublicSourceCandidate] = []
        for repo in items:
            full_name = repo.get("full_name")
            if not full_name:
                continue
            default_branch = repo.get("default_branch") or "main"
            lic_obj = repo.get("license") or {}
            lic_name = lic_obj.get("spdx_id") or lic_obj.get("name") or "See repository LICENSE"

            # Inspect repo files: first try recursive git tree (finds src/, rtl/, data/, etc.),
            # then fall back to top-level /contents API (also keeps existing mock tests working).
            files: list[PublicFileCandidate] = []
            try:
                tree_resp = self.http_get(
                    f"https://api.github.com/repos/{full_name}/git/trees/{default_branch}",
                    {"recursive": "1"},
                )
                if tree_resp.status_code == 200 and isinstance(tree_resp.json().get("tree"), list):
                    for node in tree_resp.json()["tree"]:
                        if node.get("type") != "blob":
                            continue
                        rel_path = str(node.get("path") or "")
                        size = int(node.get("size") or 0)
                        if not rel_path or size <= 0 or size > 15_000_000:
                            continue
                        # Skip hidden/build/vendor directories
                        parts = rel_path.split("/")
                        if any(p.startswith(".") or p in ("node_modules", "dist", "build", "docs", "__pycache__") for p in parts[:-1]):
                            continue
                        base_name = parts[-1]
                        if base_name.lower() in SKIP_FILENAMES:
                            continue
                        ext = Path(base_name).suffix.lower()
                        if ext in ALLOWED_TEXT_DATA_EXTS or base_name.lower().startswith("readme"):
                            files.append(
                                PublicFileCandidate(
                                    name=rel_path,
                                    download_url=f"https://raw.githubusercontent.com/{full_name}/{default_branch}/{rel_path}",
                                    size_bytes=size,
                                )
                            )
            except Exception as exc:
                logger.debug("GitHub recursive tree lookup skipped for %s: %s", full_name, exc)

            if not files:
                try:
                    c_resp = self.http_get(f"https://api.github.com/repos/{full_name}/contents", None)
                    if c_resp.status_code == 200 and isinstance(c_resp.json(), list):
                        for entry in c_resp.json():
                            if entry.get("type") != "file":
                                continue
                            name = str(entry.get("name") or "")
                            dl_url = entry.get("download_url")
                            size = int(entry.get("size") or 0)
                            if not dl_url or size <= 0 or size > 15_000_000:
                                continue
                            if name.lower() in SKIP_FILENAMES:
                                continue
                            ext = Path(name).suffix.lower()
                            if ext in ALLOWED_TEXT_DATA_EXTS or name.lower().startswith("readme"):
                                files.append(
                                    PublicFileCandidate(
                                        name=name,
                                        download_url=str(dl_url),
                                        size_bytes=size,
                                    )
                                )
                except Exception as exc:
                    logger.debug("Skipping GitHub contents lookup for %s: %s", full_name, exc)

            # Require at least one genuine substantive code/data file (not just README/Markdown/PDF docs)
            has_substantive_file = any(
                Path(f.name).suffix.lower() in SUBSTANTIVE_DATA_OR_CODE_EXTS
                and not Path(f.name).name.lower().startswith("readme")
                for f in files
            )
            if not files or not has_substantive_file:
                continue

            # Prioritize substantive code/data files first in the preview list
            files.sort(
                key=lambda f: (
                    0 if Path(f.name).suffix.lower() in SUBSTANTIVE_DATA_OR_CODE_EXTS else 1,
                    f.name.count("/"),
                    f.size_bytes,
                )
            )

            results.append(
                PublicSourceCandidate(
                    provider="github",
                    title=str(full_name),
                    description=str(repo.get("description") or "")[:300],
                    origin_url=str(repo.get("html_url") or f"https://github.com/{full_name}"),
                    version_or_release=f"branch:{default_branch} ({str(repo.get('pushed_at') or '')[:10]})",
                    license=str(lic_name),
                    score_hint=int(repo.get("stargazers_count") or 0),
                    files=files[:16],
                )
            )
        return results

    def _search_zenodo(self, query: str, limit: int = 4) -> list[PublicSourceCandidate]:
        resp = self.http_get(
            "https://zenodo.org/api/records",
            {"q": query, "type": "dataset", "size": str(limit), "sort": "bestmatch"},
        )
        if resp.status_code != 200:
            return []
        hits = resp.json().get("hits", {}).get("hits") or []
        results: list[PublicSourceCandidate] = []
        for hit in hits:
            meta = hit.get("metadata") or {}
            raw_files = hit.get("files") or []
            files: list[PublicFileCandidate] = []
            for rf in raw_files:
                name = str(rf.get("key") or "")
                dl_url = (rf.get("links") or {}).get("self")
                size = int(rf.get("size") or 0)
                if not dl_url or size <= 0 or size > 15_000_000:
                    continue
                ext = Path(name).suffix.lower()
                # Skip paper PDFs/HTML treatments when looking for genuine datasets
                if ext in DOC_ONLY_EXTS and not Path(name).name.lower().startswith("readme"):
                    continue
                files.append(
                    PublicFileCandidate(
                        name=Path(name).name,
                        download_url=str(dl_url),
                        size_bytes=size,
                    )
                )
            # Require at least one genuine substantive data/image/archive file (not just docs/PDF/HTML)
            has_substantive_file = any(
                Path(f.name).suffix.lower() not in DOC_ONLY_EXTS
                and not Path(f.name).name.lower().startswith("readme")
                for f in files
            )
            if not files or not has_substantive_file:
                continue
            lic = meta.get("license")
            lic_id = lic.get("id") if isinstance(lic, dict) else str(lic or "Open Access (Zenodo)")
            doi = hit.get("doi") or str(hit.get("id") or "")
            origin = (hit.get("links") or {}).get("self_html") or f"https://zenodo.org/records/{hit.get('id')}"
            desc = re.sub(r"<[^>]+>", " ", str(meta.get("description") or "")).strip()
            results.append(
                PublicSourceCandidate(
                    provider="zenodo",
                    title=str(meta.get("title") or f"Zenodo Record {hit.get('id')}")[:180],
                    description=desc[:300],
                    origin_url=str(origin),
                    version_or_release=f"DOI:{doi}",
                    license=str(lic_id),
                    score_hint=len(files),
                    files=files[:12],
                )
            )
        return results

    def search_candidates(
        self,
        *,
        domain: str,
        subdomain: str,
        title: str = "",
        reference_id: str = "",
        custom_query: str = "",
        ai_provider: AIProvider | None = None,
    ) -> tuple[list[str], list[PublicSourceCandidate]]:
        queries = build_search_queries(
            domain=domain,
            subdomain=subdomain,
            title=title,
            reference_id=reference_id,
            custom_query=custom_query,
            ai_provider=ai_provider,
        )
        seen_urls: set[str] = set()
        candidates: list[PublicSourceCandidate] = []

        # Decide provider priority: science/research domains search Zenodo first, engineering/CS search GitHub first
        science_first = domain in ("生命科学", "健康与医学", "物理科学", "心理与神经科学", "社会科学")
        for q in queries:
            order = (self._search_zenodo, self._search_github) if science_first else (self._search_github, self._search_zenodo)
            for fn in order:
                try:
                    found = fn(q, limit=4)
                except Exception:
                    found = []
                for cand in found:
                    if cand.origin_url not in seen_urls:
                        seen_urls.add(cand.origin_url)
                        candidates.append(cand)
            if len(candidates) >= 6:
                break

        return queries, candidates[:8]

    def download_candidate(
        self,
        candidate: PublicSourceCandidate,
        *,
        run_dir: Path,
        max_files: int = 6,
        max_total_bytes: int = 25_000_000,
    ) -> tuple[SourceEntry, list[Path]]:
        """Download real files from the chosen candidate into runs/<run_id>/input/source/."""
        input_dir = run_dir / "input"
        source_dir = input_dir / "source"
        staging_dir = input_dir / ".source_staging"
        if staging_dir.exists():
            shutil.rmtree(staging_dir)
        staging_dir.mkdir(parents=True, exist_ok=True)

        # Prefer substantive data/code/image files first, keeping sibling files from the same
        # subdirectory together (e.g. exercise-02/pastassert.sby + exercise-02/pastassert.v)
        # rather than picking 6 tiny isolated config files from 6 different folders.
        def _priority(f: PublicFileCandidate) -> tuple[int, int, int]:
            ext = Path(f.name).suffix.lower()
            # Core code/data/image files rank ahead of tiny config-only files (.sby/.cfg/.yaml)
            is_core = (
                0
                if ext in {".v", ".sv", ".vhd", ".scala", ".py", ".c", ".cpp", ".csv", ".tsv", ".json", ".jsonl", ".tif", ".tiff", ".png", ".zip", ".h5ad"}
                else 1
                if ext in SUBSTANTIVE_DATA_OR_CODE_EXTS
                else 2
            )
            return (is_core, f.name.count("/"), f.size_bytes)

        base_ordered = sorted(candidate.files, key=_priority)
        ordered: list[PublicFileCandidate] = []
        seen_f: set[str] = set()
        for f in base_ordered:
            if f.name in seen_f:
                continue
            ordered.append(f)
            seen_f.add(f.name)
            # Pull sibling files in the same non-root directory immediately next (e.g. .v + .sby)
            parent_dir = str(Path(f.name).parent)
            if parent_dir not in ("", "."):
                for sib in base_ordered:
                    if sib.name not in seen_f and str(Path(sib.name).parent) == parent_dir:
                        ordered.append(sib)
                        seen_f.add(sib.name)
        downloaded_rels: list[str] = []
        file_records: list[SourceFileRecord] = []
        total_bytes = 0
        used_names: set[str] = set()

        for f in ordered:
            if len(downloaded_rels) >= max_files:
                break
            if total_bytes + f.size_bytes > max_total_bytes and downloaded_rels:
                continue
            try:
                resp = self.http_get(f.download_url, None)
                if resp.status_code != 200 or not resp.content:
                    continue
            except Exception as exc:
                logger.debug("Skipping failed file download %s: %s", f.download_url, exc)
                continue

            # Preserve relative subpath cleanly if from recursive git tree (e.g. src/alu.v)
            rel_parts = [re.sub(r"[^A-Za-z0-9._\-]", "_", part) for part in f.name.replace("\\", "/").split("/") if part and part not in (".", "..")]
            clean_rel = "/".join(rel_parts) if rel_parts else f"file_{len(downloaded_rels) + 1}"
            if clean_rel in used_names:
                continue
            used_names.add(clean_rel)
            target = staging_dir / clean_rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(resp.content)
            size = target.stat().st_size
            total_bytes += size
            downloaded_rels.append(clean_rel)
            file_records.append(
                SourceFileRecord(
                    rel_path=f"input/source/{clean_rel}",
                    sha256=sha256_file(target),
                    size_bytes=size,
                )
            )

        if not downloaded_rels:
            shutil.rmtree(staging_dir, ignore_errors=True)
            raise WorkbenchError(
                f"未能从真实来源「{candidate.title}」({candidate.origin_url}) 成功下载可用文件，请尝试其他搜索关键词或候选源。",
                error_code="ONLINE_SOURCING_DOWNLOAD_EMPTY",
                status_code=502,
            )

        # Atomically replace old input/source/ so re-pulling never leaves stale unrelated files behind
        if source_dir.exists():
            shutil.rmtree(source_dir)
        staging_dir.rename(source_dir)
        downloaded = [source_dir / rel for rel in downloaded_rels]

        # Generate factual entry README.md documenting real provenance & downloaded files
        files_md = "\n".join(
            f"- `{rec.rel_path}` ({rec.size_bytes} bytes, sha256: `{rec.sha256[:16]}...`)"
            for rec in file_records
        )
        readme_text = (
            f"# 真实项目素材入口说明\n\n"
            f"- 来源名称：{candidate.title}\n"
            f"- 数据来源平台：{candidate.provider}\n"
            f"- 原始地址：{candidate.origin_url}\n"
            f"- 版本 / 标识：{candidate.version_or_release}\n"
            f"- 许可协议：{candidate.license}\n\n"
            f"## 简介\n\n"
            f"{candidate.description or '公开真实项目与数据文件（通过 Workbench 联网拉取并核验 SHA-256）。'}\n\n"
            f"## 已拉取的只读原始文件\n\n"
            f"{files_md}\n"
        )
        readme_path = input_dir / "README.md"
        atomic_write_text(readme_path, readme_text)
        file_records.insert(
            0,
            SourceFileRecord(
                rel_path="input/README.md",
                sha256=sha256_file(readme_path),
                size_bytes=readme_path.stat().st_size,
            ),
        )

        entry = SourceEntry(
            id="S1",
            title=candidate.title,
            origin_url=candidate.origin_url,
            version_or_release=candidate.version_or_release,
            license=candidate.license,
            description=candidate.description,
            is_synthetic=False,
            files=file_records,
        )
        return entry, downloaded
