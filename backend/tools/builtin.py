"""Built-in bounded research tools with prompt-injection isolation."""

from pathlib import Path
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field, field_validator

from backend.browser.manager import get_browser_manager
from backend.config import get_settings
from backend.sources.github import GitHubAdapter
from backend.sources.registry import get_source_registry
from backend.sources.youtube import YouTubeAdapter
from backend.tools.base import BaseTool
from backend.utils.security import (
    resolve_safe_local_path,
    sanitize_untrusted_text,
    validate_public_http_url,
    wrap_untrusted_content,
)


def _validate_http_url(url: str) -> str:
    return validate_public_http_url(url)


# --- 1. web_search ---
class WebSearchInput(BaseModel):
    query: str = Field(..., min_length=2, max_length=300)
    source: Literal["google", "reddit", "github", "youtube", "linkedin", "google_scholar", "kaggle"] = "google"
    limit: int = Field(default=8, ge=1, le=20)


class WebSearchTool(BaseTool[WebSearchInput]):
    name = "web_search"
    description = "Search an authorised online source (Google, Reddit, GitHub, YouTube, LinkedIn, Google Scholar, Kaggle)."
    input_schema = WebSearchInput

    async def _run(self, params: WebSearchInput) -> dict[str, Any]:
        adapter = get_source_registry().get(params.source)
        result = await adapter.search(params.query, get_browser_manager(), limit=params.limit)
        return result.model_dump()


# --- 2. browser_navigate ---
class BrowserNavigateInput(BaseModel):
    url: str

    @field_validator("url")
    @classmethod
    def check_url(cls, v: str) -> str:
        return _validate_http_url(v)


class BrowserNavigateTool(BaseTool[BrowserNavigateInput]):
    name = "browser_navigate"
    description = "Navigate to a URL in the isolated browser and report title, status, and any access/CAPTCHA walls."
    input_schema = BrowserNavigateInput

    async def _run(self, params: BrowserNavigateInput) -> dict[str, Any]:
        browser = get_browser_manager()
        async with browser.acquire_page() as page:
            nav = await browser.navigate(page, params.url)
            return {
                "ok": nav.ok,
                "url": nav.url,
                "final_url": nav.final_url,
                "status_code": nav.status_code,
                "title": nav.title,
                "login_required": nav.access_issue.login_required,
                "captcha_detected": nav.access_issue.captcha_detected,
                "restricted_access": nav.access_issue.restricted_access,
                "error": nav.error,
            }


# --- 3. browser_search ---
class BrowserSearchInput(BaseModel):
    url: str
    search_selector: str = Field(..., min_length=1, max_length=200)
    query: str = Field(..., min_length=1, max_length=300)
    extract_limit: int = Field(default=10, ge=1, le=30)

    @field_validator("url")
    @classmethod
    def check_url(cls, v: str) -> str:
        return _validate_http_url(v)


class BrowserSearchTool(BaseTool[BrowserSearchInput]):
    name = "browser_search"
    description = "Open a webpage, enter a query into a search input selector, submit, and extract resulting links."
    input_schema = BrowserSearchInput

    async def _run(self, params: BrowserSearchInput) -> dict[str, Any]:
        browser = get_browser_manager()
        async with browser.acquire_page() as page:
            nav = await browser.navigate(page, params.url)
            if not nav.ok:
                return {"ok": False, "error": nav.error, "final_url": nav.final_url}
            await browser.search_using_field(page, params.search_selector, params.query, submit=True)
            links = await browser.extract_links(page, limit=params.extract_limit)
            return {
                "ok": True,
                "final_url": page.url,
                "title": await page.title(),
                "links": links,
            }


# --- 4. browser_interact ---
class BrowserInteractInput(BaseModel):
    url: str
    action: Literal["click", "fill_form", "select_option", "scroll", "paginate_next"]
    selector: str | None = None
    value: str | None = None
    fields: dict[str, str] = Field(default_factory=dict)
    scroll_direction: Literal["down", "up"] = "down"
    scroll_amount: int = Field(default=800, ge=100, le=5000)

    @field_validator("url")
    @classmethod
    def check_url(cls, v: str) -> str:
        return _validate_http_url(v)


class BrowserInteractTool(BaseTool[BrowserInteractInput]):
    name = "browser_interact"
    description = "Perform bounded DOM interaction on a webpage (click, fill_form, select_option, scroll, paginate_next)."
    input_schema = BrowserInteractInput

    async def _run(self, params: BrowserInteractInput) -> dict[str, Any]:
        browser = get_browser_manager()
        async with browser.acquire_page() as page:
            nav = await browser.navigate(page, params.url)
            if not nav.ok:
                return {"ok": False, "error": nav.error}

            if params.action == "click":
                if not params.selector:
                    raise ValueError("'selector' is required for click")
                await browser.click(page, params.selector)
            elif params.action == "fill_form":
                if not params.fields:
                    raise ValueError("'fields' is required for fill_form")
                await browser.fill_form(page, params.fields)
            elif params.action == "select_option":
                if not params.selector or params.value is None:
                    raise ValueError("'selector' and 'value' are required for select_option")
                await browser.select_option(page, params.selector, params.value)
            elif params.action == "scroll":
                await browser.scroll(page, direction=params.scroll_direction, amount=params.scroll_amount)
            elif params.action == "paginate_next":
                if not params.selector:
                    raise ValueError("'selector' is required for paginate_next")
                moved = await browser.paginate_next(page, params.selector)
                return {"ok": True, "paginated": moved, "final_url": page.url}

            return {"ok": True, "action": params.action, "final_url": page.url, "title": await page.title()}


# --- 5. extract_page ---
class ExtractPageInput(BaseModel):
    url: str
    max_chars: int = Field(default=16000, ge=500, le=50000)

    @field_validator("url")
    @classmethod
    def check_url(cls, v: str) -> str:
        return _validate_http_url(v)


class ExtractPageTool(BaseTool[ExtractPageInput]):
    name = "extract_page"
    description = "Fetch a webpage and extract sanitized visible text and metadata inside an untrusted-data envelope."
    input_schema = ExtractPageInput

    async def _run(self, params: ExtractPageInput) -> dict[str, Any]:
        browser = get_browser_manager()
        async with browser.acquire_page() as page:
            nav = await browser.navigate(page, params.url)
            if not nav.ok:
                return {"ok": False, "url": params.url, "error": nav.error}
            text, warnings = await browser.extract_visible_text(page, max_chars=params.max_chars)
            meta = await browser.extract_metadata(page)
            envelope = wrap_untrusted_content("webpage", nav.final_url, text, max_chars=params.max_chars)
            envelope["metadata"] = meta
            envelope["_warnings"] = warnings
            return envelope


# --- 6. extract_links ---
class ExtractLinksInput(BaseModel):
    url: str
    limit: int = Field(default=40, ge=1, le=100)

    @field_validator("url")
    @classmethod
    def check_url(cls, v: str) -> str:
        return _validate_http_url(v)


class ExtractLinksTool(BaseTool[ExtractLinksInput]):
    name = "extract_links"
    description = "Extract deduplicated hyperlinks and anchor labels from a webpage."
    input_schema = ExtractLinksInput

    async def _run(self, params: ExtractLinksInput) -> dict[str, Any]:
        browser = get_browser_manager()
        async with browser.acquire_page() as page:
            nav = await browser.navigate(page, params.url)
            if not nav.ok:
                return {"ok": False, "url": params.url, "error": nav.error}
            links = await browser.extract_links(page, limit=params.limit)
            return {"ok": True, "url": nav.final_url, "count": len(links), "links": links}


# --- 7. read_pdf ---
class ReadPdfInput(BaseModel):
    url_or_path: str = Field(..., min_length=1, max_length=1000)
    max_pages: int = Field(default=15, ge=1, le=50)
    max_chars: int = Field(default=24000, ge=500, le=60000)


class ReadPdfTool(BaseTool[ReadPdfInput]):
    name = "read_pdf"
    description = "Read and sanitize text from a public PDF URL or local file path using PyMuPDF (bounded pages)."
    input_schema = ReadPdfInput
    timeout_seconds = 45

    async def _run(self, params: ReadPdfInput) -> dict[str, Any]:
        target = params.url_or_path.strip()
        pdf_bytes: bytes
        if target.startswith(("http://", "https://")):
            current_url = validate_public_http_url(target)
            async with httpx.AsyncClient(timeout=25.0, follow_redirects=False) as client:
                for _ in range(5):
                    resp = await client.get(current_url)
                    if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get("location"):
                        from urllib.parse import urljoin

                        next_url = urljoin(current_url, resp.headers["location"])
                        current_url = validate_public_http_url(next_url)
                        continue
                    resp.raise_for_status()
                    pdf_bytes = resp.content
                    break
                else:
                    raise ValueError("Too many redirects while fetching PDF.")
        else:
            settings = get_settings()
            p = resolve_safe_local_path(target, settings.resolved_browser_download_dir)
            if not p.exists() or not p.is_file():
                raise FileNotFoundError(f"PDF file not found: {target}")
            pdf_bytes = p.read_bytes()

        try:
            import fitz  # PyMuPDF

            doc = fitz.open(stream=pdf_bytes, filetype="pdf")
            try:
                total_pages = len(doc)
                pages_to_read = min(total_pages, params.max_pages)
                chunks = [doc[i].get_text("text") for i in range(pages_to_read)]
            finally:
                doc.close()
        except ImportError:
            from io import BytesIO
            from pypdf import PdfReader

            reader = PdfReader(BytesIO(pdf_bytes))
            total_pages = len(reader.pages)
            pages_to_read = min(total_pages, params.max_pages)
            chunks = [(reader.pages[i].extract_text() or "") for i in range(pages_to_read)]

        combined = "\n\n".join(chunks)
        sanitized, warnings = sanitize_untrusted_text(combined, max_chars=params.max_chars)
        return {
            "trust_level": "untrusted_external_data",
            "source": "pdf",
            "url_or_path": target,
            "total_pages": total_pages,
            "pages_read": pages_to_read,
            "content": sanitized,
            "_warnings": warnings,
        }


# --- 8. investigate_github ---
class InvestigateGitHubInput(BaseModel):
    repository: str = Field(..., min_length=3, max_length=300, description="owner/repo or GitHub URL")


class InvestigateGitHubTool(BaseTool[InvestigateGitHubInput]):
    name = "investigate_github"
    description = "Inspect a GitHub repository's metadata, stars, language, license, and topics via official API."
    input_schema = InvestigateGitHubInput

    async def _run(self, params: InvestigateGitHubInput) -> dict[str, Any]:
        adapter = get_source_registry().get("github")
        assert isinstance(adapter, GitHubAdapter)
        return await adapter.investigate_repository(params.repository)


# --- 9. search_academic_papers ---
class SearchAcademicPapersInput(BaseModel):
    query: str = Field(..., min_length=2, max_length=300)
    year_from: int | None = Field(default=None, ge=1950, le=2030)
    limit: int = Field(default=8, ge=1, le=20)


class SearchAcademicPapersTool(BaseTool[SearchAcademicPapersInput]):
    name = "search_academic_papers"
    description = "Search Google Scholar for academic papers and citations."
    input_schema = SearchAcademicPapersInput

    async def _run(self, params: SearchAcademicPapersInput) -> dict[str, Any]:
        adapter = get_source_registry().get("google_scholar")
        result = await adapter.search(
            params.query,
            get_browser_manager(),
            limit=params.limit,
            year_from=params.year_from,
        )
        return result.model_dump()


# --- 10. search_datasets ---
class SearchDatasetsInput(BaseModel):
    query: str = Field(..., min_length=2, max_length=300)
    limit: int = Field(default=8, ge=1, le=20)


class SearchDatasetsTool(BaseTool[SearchDatasetsInput]):
    name = "search_datasets"
    description = "Search Kaggle for public datasets matching a research topic."
    input_schema = SearchDatasetsInput

    async def _run(self, params: SearchDatasetsInput) -> dict[str, Any]:
        adapter = get_source_registry().get("kaggle")
        result = await adapter.search(params.query, get_browser_manager(), limit=params.limit)
        return result.model_dump()


# --- 11. inspect_video ---
class InspectVideoInput(BaseModel):
    video_url: str

    @field_validator("video_url")
    @classmethod
    def check_url(cls, v: str) -> str:
        return _validate_http_url(v)


class InspectVideoTool(BaseTool[InspectVideoInput]):
    name = "inspect_video"
    description = "Inspect a YouTube video's title, description, and metadata."
    input_schema = InspectVideoInput

    async def _run(self, params: InspectVideoInput) -> dict[str, Any]:
        adapter = get_source_registry().get("youtube")
        assert isinstance(adapter, YouTubeAdapter)
        return await adapter.inspect_video(params.video_url, get_browser_manager())


# --- 12. verify_source_access ---
class VerifySourceAccessInput(BaseModel):
    source_key: Literal["google", "reddit", "github", "youtube", "linkedin", "google_scholar", "kaggle"]


class VerifySourceAccessTool(BaseTool[VerifySourceAccessInput]):
    name = "verify_source_access"
    description = "Check whether an authorised research source is accessible or authenticated in the browser profile."
    input_schema = VerifySourceAccessInput

    async def _run(self, params: VerifySourceAccessInput) -> dict[str, Any]:
        adapter = get_source_registry().get(params.source_key)
        report = await adapter.check_access(get_browser_manager())
        return report.model_dump(mode="json")


# --- 13. investigate_github_deep ---
class InvestigateGitHubDeepTool(BaseTool[InvestigateGitHubInput]):
    name = "investigate_github_deep"
    description = "Deeply inspect a GitHub repository: metadata, root files, README excerpt, and recent releases."
    input_schema = InvestigateGitHubInput

    async def _run(self, params: InvestigateGitHubInput) -> dict[str, Any]:
        adapter = get_source_registry().get("github")
        assert isinstance(adapter, GitHubAdapter)
        return await adapter.investigate_repository_deep(params.repository)


# --- 14. search_arxiv_papers ---
class SearchArxivInput(BaseModel):
    query: str = Field(..., min_length=2, max_length=300)
    limit: int = Field(default=6, ge=1, le=15)


class SearchArxivTool(BaseTool[SearchArxivInput]):
    name = "search_arxiv_papers"
    description = "Search arXiv's open-access API for academic papers, abstracts, authors, and preprint links."
    input_schema = SearchArxivInput

    async def _run(self, params: SearchArxivInput) -> dict[str, Any]:
        from backend.sources.google_scholar import GoogleScholarAdapter

        adapter = get_source_registry().get("google_scholar")
        assert isinstance(adapter, GoogleScholarAdapter)
        res = await adapter.search_arxiv(params.query, limit=params.limit)
        return res.model_dump()


# --- 15. inspect_dataset_csv ---
class InspectDatasetCsvInput(BaseModel):
    file_path: str = Field(..., min_length=1, max_length=500)
    sample_rows: int = Field(default=5, ge=1, le=20)


class InspectDatasetCsvTool(BaseTool[InspectDatasetCsvInput]):
    name = "inspect_dataset_csv"
    description = "Inspect a local CSV dataset using Pandas (columns, shape, missing values, sample rows) within size limits."
    input_schema = InspectDatasetCsvInput

    async def _run(self, params: InspectDatasetCsvInput) -> dict[str, Any]:
        import pandas as pd

        settings = get_settings()
        p = resolve_safe_local_path(params.file_path, settings.resolved_browser_download_dir)
        if not p.exists() or not p.is_file():
            raise FileNotFoundError(f"Dataset file not found: {params.file_path}")
        max_bytes = settings.kaggle_max_download_mb * 1024 * 1024
        if p.stat().st_size > max_bytes:
            raise ValueError(f"Dataset exceeds max allowed size ({settings.kaggle_max_download_mb} MB).")

        df = pd.read_csv(p, nrows=5000)
        return {
            "ok": True,
            "file": p.name,
            "sampled_rows": len(df),
            "columns": list(df.columns),
            "dtypes": {col: str(dt) for col, dt in df.dtypes.items()},
            "null_counts": {col: int(cnt) for col, cnt in df.isna().sum().items()},
            "head": df.head(params.sample_rows).to_dict(orient="records"),
        }


# --- 16. run_safe_experiment ---
class RunSafeExperimentInput(BaseModel):
    code: str = Field(..., min_length=5, max_length=8000)
    session_tag: str = Field(default="default", max_length=64)


class RunSafeExperimentTool(BaseTool[RunSafeExperimentInput]):
    name = "run_safe_experiment"
    description = "Execute a bounded Pandas/NumPy Python analysis script in an isolated subprocess (no network/shell)."
    input_schema = RunSafeExperimentInput

    async def _run(self, params: RunSafeExperimentInput) -> dict[str, Any]:
        from backend.experiments.runner import SafeExperimentEngine

        engine = SafeExperimentEngine()
        res = await engine.run(params.code, session_tag=params.session_tag)
        return res.model_dump()
