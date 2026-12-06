#!/usr/bin/env python3
"""
job-apply-mcp  â€”  MCP server that automates job searching and applying
across LinkedIn, Naukri, Wellfound, Indeed India, and Hirist.

Transport: stdio  (for Claude Desktop integration)
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from pathlib import Path
from typing import Any

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent, Tool

# Ensure the project root is on sys.path so local imports work when run as a
# standalone script (e.g.  python server.py  or via Claude Desktop).
PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import load_config
from tools.profile import PROFILE
from tools.search import filter_jobs, search_jobs
from tools.apply import apply_job as apply_single_job, bulk_apply
from tools.session import SUPPORTED_PLATFORMS, interactive_login
from tools.tracker import get_application_summary

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stderr,  # MCP stdio uses stdout for protocol â€” log to stderr
)
logger = logging.getLogger("job-apply-mcp")

# ---------------------------------------------------------------------------
# Server instance
# ---------------------------------------------------------------------------
server = Server("job-apply-mcp")

# ---------------------------------------------------------------------------
# Tool catalogue
# ---------------------------------------------------------------------------

TOOLS: list[Tool] = [
    Tool(
        name="search_jobs",
        description=(
            "Search for DevOps / AI-ML / MLOps jobs across LinkedIn, Naukri, "
            "Wellfound, Indeed India, and Hirist simultaneously using browser "
            "automation.  Returns job listings ranked by relevance to the "
            "embedded candidate profile."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "keywords": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Search keywords. Defaults to the candidate's target "
                        "roles if omitted."
                    ),
                },
                "location": {
                    "type": "string",
                    "default": "India",
                    "description": "Location filter for the search.",
                },
                "experience_years": {
                    "type": "integer",
                    "default": 5,
                    "description": "Minimum years of experience.",
                },
                "remote": {
                    "type": "boolean",
                    "default": False,
                    "description": "If true, prefer remote positions.",
                },
                "platforms": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "enum": list(SUPPORTED_PLATFORMS),
                    },
                    "description": (
                        "Which platforms to search. Defaults to all 5. "
                        "Example: [\"naukri\", \"linkedin\"]"
                    ),
                },
                "days": {
                    "type": "integer",
                    "default": 30,
                    "description": (
                        "Only return jobs posted within this many days. On "
                        "LinkedIn this uses its own server-side recency "
                        "filter, so days=1 means 'past 24 hours'."
                    ),
                },
                "fetch_jd": {
                    "type": "boolean",
                    "default": True,
                    "description": (
                        "LinkedIn only. If true, opens each top candidate to "
                        "read the full job description and re-score against "
                        "it â€” more accurate but adds minutes per search. Set "
                        "false for a fast run that relies on the title gate."
                    ),
                },
            },
            "additionalProperties": False,
        },
    ),
    Tool(
        name="filter_jobs",
        description=(
            "Filter and rank a list of jobs (from search_jobs) by match score "
            "against the candidate profile.  Excludes roles in the avoid list "
            "and returns the top 20."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "jobs": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "Job list returned by search_jobs.",
                },
                "min_match_score": {
                    "type": "number",
                    "default": 0.7,
                    "description": "Minimum relevance score (0.0 â€“ 1.0).",
                },
            },
            "required": ["jobs"],
            "additionalProperties": False,
        },
    ),
    Tool(
        name="get_application_status",
        description=(
            "Retrieve tracked applications from the local database, grouped "
            "by platform and status (applied, viewed, responded, rejected)."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "days": {
                    "type": "integer",
                    "default": 7,
                    "description": "Look back this many days.",
                },
            },
            "additionalProperties": False,
        },
    ),
    Tool(
        name="save_session",
        description=(
            "Open a visible browser window so you can manually log in to a "
            "job platform.  The authenticated cookies are saved for future "
            "automated use."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "platform": {
                    "type": "string",
                    "enum": list(SUPPORTED_PLATFORMS),
                    "description": "Platform to log in to.",
                },
            },
            "required": ["platform"],
            "additionalProperties": False,
        },
    ),
    Tool(
        name="apply_job",
        description=(
            "Apply to one specific job using the existing Playwright engine. "
            "Requires a valid job URL, platform and authenticated session. "
            "Reports success, failure or manual review."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "job_url": {"type": "string"},
                "platform": {
                    "type": "string",
                    "enum": list(SUPPORTED_PLATFORMS),
                },
                "job_title": {"type": "string", "default": ""},
                "company": {"type": "string", "default": ""},
                "cover_note": {"type": "string", "default": ""},
                "match_score": {"type": "number", "default": 0.0},
            },
            "required": ["job_url", "platform"],
            "additionalProperties": False,
        },
    ),
    Tool(
        name="bulk_apply",
        description=(
            "Apply to a list of previously searched and filtered jobs. "
            "Each job must contain apply_url and platform. "
            "Defaults to dry_run=true. Only execute real applications "
            "when the user explicitly authorizes submission and dry_run=false "
            "is provided. Returns applied, skipped and failed lists."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "jobs": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "apply_url": {"type": "string"},
                            "platform": {
                                "type": "string",
                                "enum": list(SUPPORTED_PLATFORMS),
                            },
                            "title": {"type": "string"},
                            "company": {"type": "string"},
                            "cover_note": {"type": "string"},
                            "match_score": {"type": "number"},
                        },
                        "required": ["apply_url", "platform"],
                        "additionalProperties": True,
                    },
                },
                "max_applications": {
                    "type": "integer",
                    "default": 5,
                    "minimum": 1,
                    "maximum": 20,
                },
                "dry_run": {
                    "type": "boolean",
                    "default": True,
                },
                "max_per_company": {
                    "type": "integer",
                    "default": 2,
                    "minimum": 1,
                },
                "company_window_days": {
                    "type": "integer",
                    "default": 1,
                    "minimum": 1,
                },
            },
            "required": ["jobs"],
            "additionalProperties": False,
        },
    ),
    Tool(
        name="auto_apply_jobs",
        description=(
            "Complete Naukri job automation in one call. Searches jobs, "
            "filters by candidate profile and experience, excludes configured "
            "companies, checks duplicates and company limits, and runs the "
            "bulk application engine. Preview by default. Actual submissions "
            "require both dry_run=false and confirm_submit=true."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "keywords": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Target job roles. Defaults to candidate profile roles.",
                },
                "location": {
                    "type": "string",
                    "default": "Hyderabad",
                },
                "experience_years": {
                    "type": "integer",
                    "default": 5,
                },
                "days": {
                    "type": "integer",
                    "default": 30,
                },
                "min_match_score": {
                    "type": "number",
                    "default": 0.60,
                },
                "max_applications": {
                    "type": "integer",
                    "default": 10,
                    "minimum": 1,
                    "maximum": 20,
                },
                "max_per_company": {
                    "type": "integer",
                    "default": 2,
                    "minimum": 1,
                },
                "company_window_days": {
                    "type": "integer",
                    "default": 1,
                    "minimum": 1,
                },
                "dry_run": {
                    "type": "boolean",
                    "default": True,
                },
                "confirm_submit": {
                    "type": "boolean",
                    "default": False,
                    "description": "Must be true to authorize actual submissions.",
                },
            },
            "additionalProperties": False,
        },
    ),
]


@server.list_tools()
async def list_tools() -> list[Tool]:
    return TOOLS


# ---------------------------------------------------------------------------
# Tool dispatch
# ---------------------------------------------------------------------------

@server.call_tool()
async def call_tool(name: str, arguments: dict[str, Any]) -> list[TextContent]:
    logger.info("Tool called: %s  args=%s", name, json.dumps(arguments, default=str)[:500])

    try:
        if name == "search_jobs":
            result = await search_jobs(
                keywords=arguments.get("keywords"),
                location=arguments.get("location", "India"),
                experience_years=arguments.get("experience_years", 5),
                remote=arguments.get("remote", False),
                platforms=arguments.get("platforms"),
                days=arguments.get("days", 30),
                fetch_jd=arguments.get("fetch_jd", True),
            )
            result = [
                {key: value for key, value in job.items()
                 if key != "_full_description"}
                for job in result
            ]
            return [TextContent(
                type="text",
                text=json.dumps({
                    "jobs_found": len(result),
                    "jobs": result,
                }, indent=2),
            )]

        elif name == "filter_jobs":
            result = filter_jobs(
                jobs=arguments["jobs"],
                min_match_score=arguments.get("min_match_score", 0.7),
            )
            return [TextContent(
                type="text",
                text=json.dumps({
                    "filtered_count": len(result),
                    "jobs": result,
                }, indent=2),
            )]

        elif name == "apply_job":
            result = await apply_single_job(
                job_url=arguments["job_url"],
                platform=arguments["platform"],
                job_title=arguments.get("job_title", ""),
                company=arguments.get("company", ""),
                cover_note=arguments.get("cover_note", ""),
                match_score=arguments.get("match_score", 0.0),
            )
            return [TextContent(
                type="text",
                text=json.dumps(result, indent=2, default=str),
            )]

        elif name == "auto_apply_jobs":
            dry_run = arguments.get("dry_run", True)
            confirm_submit = arguments.get("confirm_submit", False)

            if not dry_run and not confirm_submit:
                return [TextContent(
                    type="text",
                    text=json.dumps({
                        "error": (
                            "Actual submissions require explicit authorization. "
                            "Set confirm_submit=true together with dry_run=false."
                        )
                    }, indent=2),
                )]

            jobs = await search_jobs(
                keywords=arguments.get("keywords"),
                location=arguments.get("location", "Hyderabad"),
                experience_years=arguments.get("experience_years", 5),
                platforms=["naukri"],
                days=arguments.get("days", 30),
                fetch_jd=False,
            )

            shortlist = filter_jobs(
                jobs=jobs,
                min_match_score=arguments.get("min_match_score", 0.60),
                max_days_old=arguments.get("days", 30),
            )

            application_result = await bulk_apply(
                jobs=shortlist,
                max_applications=arguments.get("max_applications", 10),
                dry_run=dry_run,
                max_per_company=arguments.get("max_per_company", 2),
                company_window_days=arguments.get("company_window_days", 1),
            )

            result = {
                "search_summary": {
                    "jobs_found": len(jobs),
                    "jobs_shortlisted": len(shortlist),
                    "platform": "naukri",
                },
                "application_run": application_result,
            }

            return [TextContent(
                type="text",
                text=json.dumps(result, indent=2, default=str),
            )]

        elif name == "bulk_apply":
            result = await bulk_apply(
                jobs=arguments["jobs"],
                max_applications=arguments.get("max_applications", 5),
                dry_run=arguments.get("dry_run", True),
                max_per_company=arguments.get("max_per_company", 2),
                company_window_days=arguments.get("company_window_days", 1),
            )
            return [TextContent(
                type="text",
                text=json.dumps(result, indent=2, default=str),
            )]

        elif name == "get_application_status":
            result = get_application_summary(
                days=arguments.get("days", 7),
            )
            return [TextContent(type="text", text=json.dumps(result, indent=2, default=str))]

        elif name == "save_session":
            result = await interactive_login(
                platform=arguments["platform"],
            )
            return [TextContent(type="text", text=json.dumps(result, indent=2))]

        else:
            return [TextContent(
                type="text",
                text=json.dumps({"error": f"Unknown tool: {name}"}),
            )]

    except Exception as exc:
        logger.exception("Tool %s failed", name)
        return [TextContent(
            type="text",
            text=json.dumps({"error": str(exc)}),
        )]


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

async def main() -> None:
    logger.info("Starting job-apply-mcp server (stdio transport)")
    async with stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            server.create_initialization_options(),
        )


if __name__ == "__main__":
    asyncio.run(main())


