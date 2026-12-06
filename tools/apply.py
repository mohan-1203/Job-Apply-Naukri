"""
apply_job   â€” automate a single application via Playwright.
bulk_apply  â€” iterate over a job list with delays, skip duplicates.
"""

from __future__ import annotations

import asyncio
import logging
import random
import re
from typing import Any

from playwright.async_api import Page, async_playwright

from pathlib import Path

from config import APP_DIR, AppConfig, get_user_agent, load_config
from tools.session import load_cookies, save_cookies_from_context
from tools.tracker import (
    count_recent_applications_for_company,
    is_already_applied,
    record_application,
)

BROWSER_PROFILES_DIR = APP_DIR / "browser-profiles"

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Smart form auto-filler
# ---------------------------------------------------------------------------

async def _autofill_fields(page: Page, cfg: AppConfig) -> int:
    """
    Scan all visible input/select/textarea fields on the page and fill them
    using the autofill config via JavaScript for reliability.
    Returns the number of fields filled.
    """
    af = cfg.autofill
    if not af:
        return 0

    # Build the full answer map to pass into JS
    answers: dict[str, str] = {
        "name": cfg.name,
        "email": cfg.email,
        "phone": cfg.phone,
        "gender": af.get("gender", ""),
        "date_of_birth": af.get("date_of_birth", ""),
        "dob": af.get("date_of_birth", ""),
        "notice_period": af.get("notice_period", ""),
        "notice period": af.get("notice_period", ""),
        "current_ctc": af.get("current_ctc", ""),
        "current ctc": af.get("current_ctc", ""),
        "current salary": af.get("current_ctc", ""),
        "expected_ctc": af.get("expected_ctc", ""),
        "expected ctc": af.get("expected_ctc", ""),
        "expected salary": af.get("expected_ctc", ""),
        "total_experience": af.get("total_experience", ""),
        "total experience": af.get("total_experience", ""),
        "years of experience": af.get("total_experience", ""),
        "overall experience": af.get("total_experience", ""),
        "location": af.get("preferred_locations", [""])[0] if af.get("preferred_locations") else cfg.location,
        "city": af.get("preferred_locations", [""])[0] if af.get("preferred_locations") else cfg.location,
        "preferred location": af.get("preferred_locations", [""])[0] if af.get("preferred_locations") else cfg.location,
        "current location": cfg.location,
    }
    # Add experience keywords
    for k, v in af.get("experience", {}).items():
        answers[k.lower()] = v

    pref_locs = af.get("preferred_locations", [])

    # ---- Use JavaScript to find and fill all visible fields ----
    filled = await page.evaluate('''(config) => {
        const answers = config.answers;
        const prefLocs = config.prefLocs;
        let filled = 0;

        function getContext(el) {
            const ph = (el.placeholder || "").toLowerCase();
            const nm = (el.name || "").toLowerCase();
            const ar = (el.getAttribute("aria-label") || "").toLowerCase();
            const id = el.id || "";
            let lbl = "";
            if (id) {
                const labelEl = document.querySelector('label[for="' + id + '"]');
                if (labelEl) lbl = labelEl.textContent.toLowerCase();
            }
            // Also check parent/sibling text
            const parent = el.closest("div, li, td, span, label");
            const parentText = parent ? parent.textContent.toLowerCase().substring(0, 200) : "";
            return (ph + " " + nm + " " + ar + " " + lbl + " " + parentText).toLowerCase();
        }

        function isVisible(el) {
            return el.offsetParent !== null || el.offsetWidth > 0 || el.offsetHeight > 0;
        }

        function triggerChange(el) {
            el.dispatchEvent(new Event("input", {bubbles: true}));
            el.dispatchEvent(new Event("change", {bubbles: true}));
        }

        // --- Text/number/tel inputs and textareas ---
        const inputs = document.querySelectorAll(
            'input[type="text"], input[type="number"], input[type="tel"], ' +
            'input:not([type]), textarea'
        );
        for (const inp of inputs) {
            if (!isVisible(inp)) continue;
            if (inp.value && inp.value.trim()) continue;
            // Skip search bars
            if (inp.placeholder && /search|keyword/i.test(inp.placeholder)) continue;

            const ctx = getContext(inp);
            let matched = false;

            // Try each answer key against the context
            for (const [key, val] of Object.entries(answers)) {
                if (!val) continue;
                const parts = key.split(/\s+/);
                if (parts.every(p => ctx.includes(p))) {
                    // Extra guard: don't fill "company name" with person name
                    if (key === "name" && (ctx.includes("company") || ctx.includes("job"))) continue;
                    const nativeSetter = Object.getOwnPropertyDescriptor(
                        window.HTMLInputElement.prototype, 'value'
                    )?.set || Object.getOwnPropertyDescriptor(
                        window.HTMLTextAreaElement.prototype, 'value'
                    )?.set;
                    if (nativeSetter) {
                        nativeSetter.call(inp, val);
                    } else {
                        inp.value = val;
                    }
                    triggerChange(inp);
                    filled++;
                    matched = true;
                    break;
                }
            }
        }

        // --- Select dropdowns ---
        const selects = document.querySelectorAll("select");
        for (const sel of selects) {
            if (!isVisible(sel)) continue;
            const ctx = getContext(sel);
            const options = Array.from(sel.options).map(o => ({
                text: o.textContent.toLowerCase().trim(),
                value: o.value
            }));

            let chosen = null;

            if (ctx.includes("gender")) {
                const target = (answers.gender || "male").toLowerCase();
                chosen = options.find(o => o.text.includes(target));
            } else if (ctx.includes("location") || ctx.includes("city") || ctx.includes("preferred")) {
                for (const pref of prefLocs) {
                    chosen = options.find(o => o.text.includes(pref.toLowerCase()));
                    if (chosen) break;
                }
            } else if (ctx.includes("notice")) {
                const target = (answers.notice_period || "immediate").toLowerCase();
                chosen = options.find(o => o.text.includes(target));
            } else if (ctx.includes("experience") || ctx.includes("exp")) {
                chosen = options.find(o => /[34]/.test(o.text));
            }

            if (chosen) {
                sel.value = chosen.value;
                triggerChange(sel);
                filled++;
            }
        }

        // --- Radio buttons ---
        const radios = document.querySelectorAll('input[type="radio"]');
        const radioGroups = {};
        for (const r of radios) {
            if (!isVisible(r)) continue;
            const name = r.name || "";
            if (!radioGroups[name]) radioGroups[name] = [];
            const label = (r.closest("label") || r.parentElement);
            const labelText = label ? label.textContent.toLowerCase().trim() : "";
            radioGroups[name].push({el: r, value: (r.value || "").toLowerCase(), label: labelText});
        }
        for (const [name, group] of Object.entries(radioGroups)) {
            const ctx = name.toLowerCase();
            let target = null;
            if (ctx.includes("gender")) target = (answers.gender || "male").toLowerCase();
            else if (ctx.includes("location") || ctx.includes("remote")) target = prefLocs[0]?.toLowerCase();

            if (target) {
                const match = group.find(r => r.value.includes(target) || r.label.includes(target));
                if (match) {
                    match.el.checked = true;
                    match.el.dispatchEvent(new Event("change", {bubbles: true}));
                    filled++;
                }
            }
        }

        return filled;
    }''', {"answers": answers, "prefLocs": pref_locs})

    if filled:
        logger.info("Autofill: filled %d fields", filled)
    return filled


# ---------------------------------------------------------------------------
# Resume upload helper
# ---------------------------------------------------------------------------

async def _upload_resume(page: Page, resume_path: str) -> bool:
    """
    Find any file-upload input on the page and upload the resume.
    Uses multiple strategies for maximum compatibility.
    Returns True if a file was uploaded.
    """
    # Strategy 1: Make ALL file inputs fully visible and interactable
    count = await page.evaluate('''() => {
        const inputs = document.querySelectorAll('input[type="file"]');
        for (const inp of inputs) {
            inp.style.cssText = "display:block !important; visibility:visible !important; opacity:1 !important; width:100px !important; height:30px !important; position:relative !important; z-index:99999 !important;";
            // Also make parents visible
            let parent = inp.parentElement;
            for (let i = 0; i < 5 && parent; i++) {
                parent.style.overflow = "visible";
                parent.style.display = "block";
                parent = parent.parentElement;
            }
        }
        return inputs.length;
    }''')

    if count > 0:
        # Try page.set_input_files with selector (more reliable than element handle)
        try:
            await page.set_input_files("input[type='file']", resume_path)
            logger.info("Resume uploaded via page.set_input_files")
            await page.wait_for_timeout(2000)
            return True
        except Exception as e:
            logger.debug("page.set_input_files failed: %s", e)

        # Fallback: try each file input element
        file_inputs = await page.query_selector_all("input[type='file']")
        for fi in file_inputs:
            try:
                await fi.set_input_files(resume_path)
                logger.info("Resume uploaded via element.set_input_files")
                await page.wait_for_timeout(2000)
                return True
            except Exception as e:
                logger.debug("element.set_input_files failed: %s", e)

    # Strategy 2: Click upload button/label and intercept file chooser
    upload_selectors = [
        "button:has-text('Upload')", "button:has-text('Attach')",
        "a:has-text('Upload Resume')", "a:has-text('Attach Resume')",
        "label:has-text('Upload')", "label:has-text('Attach')",
        "span:has-text('Upload Resume')", "span:has-text('upload resume')",
        "div:has-text('Upload Resume')",
        "label[for*='file']", "label[for*='resume']", "label[for*='upload']",
    ]
    for sel in upload_selectors:
        btn = await page.query_selector(sel)
        if btn:
            try:
                visible = await btn.is_visible()
                if not visible:
                    continue
                async with page.expect_file_chooser(timeout=5000) as fc_info:
                    await btn.click()
                file_chooser = await fc_info.value
                await file_chooser.set_files(resume_path)
                logger.info("Resume uploaded via file chooser (%s)", sel)
                await page.wait_for_timeout(2000)
                return True
            except Exception:
                pass

    # Strategy 3: Click ANY element that mentions upload/resume and intercept
    try:
        upload_el = await page.evaluate('''() => {
            const els = document.querySelectorAll('*');
            for (const el of els) {
                if (el.offsetParent === null) continue;
                const t = el.textContent.trim().toLowerCase();
                if (t.length < 50 && (t.includes('upload resume') || t.includes('attach resume') || t === 'upload' || t === 'attach')) {
                    return true;
                }
            }
            return false;
        }''')
        if upload_el:
            async with page.expect_file_chooser(timeout=5000) as fc_info:
                await page.click("text=/upload|attach/i")
            file_chooser = await fc_info.value
            await file_chooser.set_files(resume_path)
            logger.info("Resume uploaded via text-match click")
            await page.wait_for_timeout(2000)
            return True
    except Exception:
        pass

    return False


# ---------------------------------------------------------------------------
# CAPTCHA detection helper
# ---------------------------------------------------------------------------

async def _detect_captcha(page: Page) -> bool:
    """Check VISIBLE page text for CAPTCHA indicators (avoids false positives from scripts)."""
    try:
        text = (await page.inner_text("body")).lower()
    except Exception:
        text = (await page.content()).lower()
    indicators = ("recaptcha", "hcaptcha", "cf-challenge", "verify you are human")
    return any(ind in text for ind in indicators)


# ---------------------------------------------------------------------------
# Per-platform apply helpers
# ---------------------------------------------------------------------------


def _match_single_choice_answer(options, expected_answer):
    """
    Return the first option matching a saved single-choice answer.
    Supports expanded labels such as 'Yes, willing to relocate'.
    """
    expected = str(expected_answer or "").strip().lower()
    if not expected:
        return None

    for i, option in enumerate(options):
        label = str(option.get("label", "")).strip().lower()
        value = str(option.get("value", "")).strip().lower()

        label_match = (
            label == expected
            or label.startswith(expected + ",")
            or label.startswith(expected + " ")
            or label.startswith(expected + "-")
            or label.startswith(expected + "?")
            or label.startswith(expected + "?")
            or label.startswith(expected + "(")
        )

        if label_match or value == expected:
            return i

    return None


def _experience_answer(q: str, af: dict, exp_map: dict) -> str | None:
    """
    Years-of-experience answer for a question (already lower-cased).

    A question naming a specific technology we don't list must NOT inherit
    the blanket total-experience figure â€” that would claim years of
    experience in tools the candidate has never used. Unknown technologies require manual review.
    Only genuinely total/overall questions get the blanket number.
    """
    for kw, yrs in exp_map.items():
        if re.search(
            rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", q
        ):
            return str(yrs)
    total = str(af["total_experience"]) if af.get("total_experience") not in (None, "") else None
    if re.search(r"\b(total|overall|cumulative|relevant|professional)\b", q):
        return total or ""

    # Only answer 0 when the question actually names a subject we don't
    # recognise. A bare preposition is not enough â€” "experience in years"
    # and "experience in this role" are generic phrasings, and treating
    # them as unknown skills wrongly answered 0 for real DevOps questions.
    # Detect both "experience in Kubernetes" and
    # "years of Kubernetes experience".
    m = re.search(
        r"\b(?:years?|yrs?)\s+of\s+"
        r"([a-z0-9][a-z0-9 .+#/&-]{0,39}?)"
        r"(?=\s+experience\b|[?.,]|$)",
        q,
    )
    if not m:
        m = re.search(
            r"\b(?:with|in|using)\s+"
            r"([a-z0-9][a-z0-9 .+#/&-]{0,39}?)"
            r"(?=\s+(?:experience|for|as)\b|[?.,]|$)",
            q,
        )
    if not m:
        return total or ""
    subject = m.group(1)
    subject = re.sub(r"\b(years?|yrs?|experience|exp|do|you|have|the|a|an)\b", " ", subject)
    subject = re.sub(r"\s+", " ", subject).strip(" ?.,")
    generic = {
        "", "this role", "role", "similar role", "field", "this field",
        "industry", "this industry", "domain", "this domain", "it",
        "software", "technology", "tech", "same", "this", "total",
    }
    if subject in generic:
        return total or ""
    return None


def _classify_linkedin_text_answer(
    label: str, af: dict, exp_map: dict, cfg: AppConfig,
) -> str | None:
    """Return a verified answer, or None when the question is unknown."""
    q = label.lower()

    if "current" in q and "ctc" in q:
        return str(af["current_ctc"]) if af.get("current_ctc") else None
    if "expected" in q and ("ctc" in q or "salary" in q):
        return str(af["expected_ctc"]) if af.get("expected_ctc") else None
    if any(term in q for term in ("ctc", "salary", "lpa", "compensation")):
        key = "current_ctc" if "current" in q else "expected_ctc"
        return str(af[key]) if af.get(key) else None

    if "experience" in q or "years" in q or re.search(r"\\bexp\\b", q):
        return _experience_answer(q, af, exp_map)

    if "notice" in q:
        if "negotia" in q:
            if re.search(r"how many|number of", q):
                value = af.get("notice_period_negotiable_days")
            else:
                value = af.get("notice_period_negotiable")
        else:
            value = af.get("notice_period")
        return str(value) if value not in (None, "") else None

    if re.search(r"last working day|\\blwd\\b|when.*leave|when.*available|when.*join", q):
        value = af.get("last_working_day")
        return str(value) if value not in (None, "") else None

    if re.search(r"primary cloud|preferred cloud|main cloud|cloud platform|which cloud", q):
        value = af.get("primary_cloud")
        return str(value) if value not in (None, "") else None

    if re.search(r"contract|contractual|c2h|contract.based|contract to hire", q):
        value = af.get("contract_based")
        return str(value) if value not in (None, "") else None

    if re.search(r"how many (organi[sz]ations|companies|employers)|number of (organi[sz]ations|companies|employers)", q):
        value = af.get("total_organizations")
        return str(value) if value not in (None, "") else None

    if re.search(r"certificat|certified", q):
        certs = [c.lower() for c in af.get("certifications", [])]
        return "Yes" if any(c and c in q for c in certs) else None

    if re.search(r"current status|employment status|serving notice|resigned", q):
        value = af.get("current_status")
        return str(value).split(",")[0].strip() if value else None

    if "phone" in q or "mobile" in q:
        return cfg.phone or None

    if "location" in q or "city" in q:
        if "preferred" in q:
            pref = af.get("preferred_locations", [])
            return str(pref[0]) if pref else None
        return cfg.location if cfg.location and cfg.location != "India" else None

    if "name" in q and "company" not in q:
        return cfg.name or None

    if "email" in q:
        return cfg.email or None

    return None


def _classify_linkedin_select(
    label: str, options: list[str], af: dict, exp_map: dict, cfg: AppConfig,
) -> str | None:
    """
    Pick an option for a LinkedIn <select> screening question.

    Factual questions (currently serving notice, currently in <city>,
    holding a certification) are answered from config so we never
    misrepresent the candidate; willingness-style questions default to Yes.
    Returns the option text to select, or None if there's nothing to pick.
    """
    q = label.lower()
    placeholders = {"", "-", "select an option", "please select", "choose an option"}
    real = [o for o in options if o.strip().lower() not in placeholders]
    if not real:
        return None

    def pick(prefix: str) -> str | None:
        return next((o for o in real if o.strip().lower().startswith(prefix)), None)

    yes, no = pick("yes"), pick("no")

    if yes and no and len(real) <= 3:
        # --- factual: are you currently serving notice? ---
        if re.search(r"serving\s+(the\s+)?notice", q):
            status = (af.get("current_status") or "").lower()
            resigned = "resigned" in status and "not resigned" not in status
            return yes if (resigned or "serving" in status) else no
        # --- factual: are you currently in <city>? ---
        m = re.search(r"currently\s+(?:in|based in|located in|residing in)\s+([a-z\s]+)", q)
        if m:
            city = m.group(1).strip().rstrip("?").strip()
            home = (cfg.location or "").lower()
            return yes if city and city in home else no
        # --- factual: do you hold certification X? ---
        if re.search(r"certificat|certified", q):
            certs = [c.lower() for c in af.get("certifications", [])]
            return yes if any(c and c in q for c in certs) else no
        # Relocation is answered only from the verified saved preference.
        if "relocat" in q or "willing to move" in q:
            willingness = str(
                af.get("relocation_willingness", "")
            ).strip().lower()

            if willingness == "yes":
                return yes
            if willingness == "no":
                return no

            return None

        # Unknown yes/no questions must be reviewed manually.
        return None

    # Numeric option lists (e.g. years of experience) â€” pick the closest
    # option to the configured figure, preferring a skill-specific value.
    ranges: list[tuple[float, float, str]] = []
    for o in real:
        found = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", o)]
        if found:
            lo, hi = found[0], (found[1] if len(found) > 1 else found[0])
            # "5+ years" is open-ended upward.
            if "+" in o and len(found) == 1:
                hi = float("inf")
            ranges.append((lo, hi, o))
    if ranges:
        try:
            target = float(_experience_answer(q, af, exp_map))
        except (TypeError, ValueError):
            return None
        # Prefer the bucket the target actually falls inside ("2-5 years"
        # for 4) before falling back to the nearest midpoint.
        inside = [r for r in ranges if r[0] <= target <= r[1]]
        if inside:
            return min(inside, key=lambda r: r[1] - r[0])[2]
        return min(ranges, key=lambda r: abs((r[0] + min(r[1], r[0] + 20)) / 2 - target))[2]

    return None

async def _apply_linkedin(page: Page, cfg: AppConfig, cover_note: str) -> dict[str, Any]:
    """Apply via LinkedIn Easy Apply, answering screening questions like Naukri."""
    try:
        af = cfg.autofill or {}
        exp_map = dict(
            sorted(
                ((k.lower(), v) for k, v in af.get("experience", {}).items()),
                key=lambda kv: -len(kv[0]),
            )
        )
        qa_log: list[dict[str, str]] = []

        # The Easy Apply control is NOT always a <button>: LinkedIn also
        # ships a variant that renders it as an <a>. Search buttons, links
        # and role=button alike.
        #
        # Match the text EXACTLY ('easy apply'), never as a substring â€” the
        # "similar jobs" cards further down the page also contain the words
        # "Easy Apply" inside a long label, and clicking one of those would
        # navigate to a completely different job.
        #
        # Don't gate on className either: LinkedIn's class names are build
        # hashes, so the old 'jobs-apply' check could never match.
        clicked = None
        for _ in range(12):
            clicked = await page.evaluate('''() => {
                const els = document.querySelectorAll('button, a, [role="button"]');
                for (const el of els) {
                    if (el.offsetParent === null) continue;
                    const aria = (el.getAttribute('aria-label') || '').trim().toLowerCase();
                    const text = (el.textContent || '').trim().toLowerCase();
                    if (aria.startsWith('easy apply to') || text === 'easy apply') {
                        const href = el.tagName === 'A' ? el.getAttribute('href') : null;
                        if (!href) el.click();
                        return {href: href};
                    }
                }
                return null;
            }''')
            if clicked:
                break
            await page.wait_for_timeout(500)

        if not clicked:
            return {"success": False, "error": "No Easy Apply button â€” external apply, skipped"}

        # When the control is an <a>, a synthetic .click() is a no-op â€”
        # navigate to its href (LinkedIn's server-driven apply flow URL)
        # instead, otherwise nothing ever happens and we'd wrongly report
        # the job as external-apply.
        href = clicked.get("href")
        if href:
            if href.startswith("/"):
                href = "https://www.linkedin.com" + href
            await page.goto(href, wait_until="domcontentloaded", timeout=30_000)
            await page.wait_for_timeout(2000)

        # LinkedIn ships two apply-flow variants: a native <dialog> opened
        # via showModal(), and a server-driven flow that renders a plain
        # container with role="dialog". Handle both. Playwright's
        # wait_for(state="visible") is unreliable for native <dialog>, so
        # poll instead: a <dialog> counts as open only when .open is true,
        # while a role="dialog" container just has to be present.
        modal = page.locator('dialog, [role="dialog"]').first
        modal_open = False
        for _ in range(20):
            modal_open = await page.evaluate("""() => {
                const d = document.querySelector('dialog');
                if (d) return !!d.open;
                return !!document.querySelector('[role="dialog"]');
            }""")
            if modal_open:
                break
            await page.wait_for_timeout(500)
        if not modal_open:
            return {"success": False, "error": "Easy Apply modal did not open in time"}

        for step in range(10):
            if await modal.count() == 0:
                break

            # The dialog can report open=True (or a page transition can
            # complete) before React hydrates its actual content â€” a lone
            # progress bar or loading text can appear before any real input
            # or actionable button exists, so require one of THOSE
            # specifically, not just any dialog content.
            for _ in range(20):
                has_content = await page.evaluate(
                    """() => {
                        const d = (document.querySelector('dialog') || document.querySelector('[role="dialog"]'));
                        if (!d) return false;
                        if (d.querySelector('input')) return true;
                        const btns = Array.from(d.querySelectorAll('button')).map(b => b.textContent.trim());
                        return btns.some(t => t === 'Next' || t === 'Review' || t === 'Submit application');
                    }"""
                )
                if has_content:
                    break
                await page.wait_for_timeout(400)
            if has_content:
                await page.wait_for_timeout(500)

            text = (await modal.inner_text()).lower()
            if "application sent" in text or "application submitted" in text or "your application was sent" in text:
                return {"success": True, "confirmation": f"LinkedIn Easy Apply submitted (answered {len(qa_log)} questions)", "qa_log": qa_log}

            # --- Resume page: make sure OUR configured resume is selected ---
            resume_name = Path(cfg.resume_path).name if cfg.resume_exists else ""
            if resume_name:
                card = modal.get_by_text(resume_name, exact=False)
                if await card.count() > 0:
                    is_selected = await page.evaluate(
                        """(name) => {
                            const modal = (document.querySelector('dialog') || document.querySelector('[role="dialog"]'));
                            const radios = modal.querySelectorAll('input[type="radio"]');
                            for (const r of radios) {
                                const card = r.closest('div[role="button"], div');
                                if (card && card.textContent.includes(name)) return r.checked;
                            }
                            return null;
                        }""",
                        resume_name,
                    )
                    if is_selected is False:
                        try:
                            await card.first.click()
                        except Exception:
                            pass
                elif cfg.resume_exists:
                    file_input = modal.locator("input[type='file']")
                    if await file_input.count() > 0:
                        await file_input.first.set_input_files(cfg.resume_path)
                        await page.wait_for_timeout(1000)

            # --- Fill empty required text/number/tel inputs ---
            # Query ALL non-special-purpose inputs and check the resolved
            # `.type` IDL property (defaults to "text"), rather than an
            # attribute-selector like input[type="text"] â€” some fields
            # (e.g. a "Location (city)" autocomplete) omit the type
            # attribute entirely and were silently invisible to this query.
            fields = await page.evaluate("""() => {
                const modal = (document.querySelector('dialog') || document.querySelector('[role="dialog"]'));
                if (!modal) return [];
                const skip = new Set(['radio', 'checkbox', 'file', 'hidden', 'submit', 'button', 'image', 'range', 'color', 'date', 'time', 'datetime-local']);
                const inputs = Array.from(modal.querySelectorAll('input')).filter(el => !skip.has(el.type));
                inputs.push(...modal.querySelectorAll('textarea'));
                const out = [];
                inputs.forEach(el => {
                    if (el.offsetParent === null) return;
                    let label = el.getAttribute('aria-label') || '';
                    if (!label && el.id) {
                        const lbl = modal.querySelector('label[for="' + el.id + '"]');
                        if (lbl) label = lbl.textContent.trim();
                    }
                    out.push({id: el.id, label, value: el.value});
                });
                return out;
            }""")
            unanswered_text = []
            for f in fields:
                if f["value"] or not f["label"]:
                    continue
                value = _classify_linkedin_text_answer(f["label"].lower(), af, exp_map, cfg)
                if value is None:
                    unanswered_text.append(f["label"][:120])
                    continue
                locator = modal.locator(f'[id="{f["id"]}"]')
                try:
                    await locator.fill(value)
                    qa_log.append({"question": f["label"][:120], "answer": value, "type": "text"})
                except Exception as exc:
                    logger.warning("LinkedIn: failed to fill %r: %s", f["label"], exc)

            if unanswered_text:
                return {
                    "success": False,
                    "needs_review": True,
                    "error": "Manual review required for unanswered text questions: " + "; ".join(unanswered_text),
                    "qa_log": qa_log,
                }

            # --- Radio-button questions ---
            # LinkedIn wraps each option in a custom div[role="radio"] whose
            # OWN aria-label holds the real option text ("Yes"/"No") â€” the
            # native <input>'s associated <label for=""> exists but is
            # empty, and the fieldset has no <legend>; the actual question
            # text is a <p> sibling immediately before the fieldset. Decide
            # and click within a single evaluate call (like the Naukri
            # radio logic) so the click lands on the real interactive
            # element rather than a possibly non-interactive native input.
            radio_result = await page.evaluate("""(config) => {
                const af = config.af;
                const expMap = config.expMap;
                const modal = document.querySelector('dialog') || document.querySelector('[role="dialog"]');
                if (!modal) return {answered: [], unanswered: []};

                const answered = [];
                const unanswered = [];

                modal.querySelectorAll('fieldset').forEach(fs => {
                    const radios = Array.from(fs.querySelectorAll('input[type="radio"]'));
                    if (!radios.length || radios.some(r => r.checked)) return;

                    let question = fs.querySelector('legend')?.textContent.trim()
                        || fs.getAttribute('aria-label') || '';
                    if (!question) {
                        const prev = fs.previousElementSibling;
                        if (prev && prev.tagName === 'P') question = prev.textContent.trim();
                    }
                    const q = question.toLowerCase();

                    const options = radios.map(r => {
                        const wrapper = r.closest('[role="radio"]');
                        let label = wrapper?.getAttribute('aria-label') || '';
                        if (!label) {
                            const lbl = document.querySelector('label[for="' + r.id + '"]');
                            label = lbl?.textContent.trim() || r.value || '';
                        }
                        return {target: wrapper || r, label};
                    });

                    let chosen = null;

                    if (/certificat|certified/.test(q)) {
                        const certs = (af.certifications || []).map(c => c.toLowerCase());
                        const hasCert = certs.some(c => c && q.includes(c));
                        if (hasCert) chosen = options.find(o => /^yes\b/i.test(o.label));
                    } else if (/relocat/.test(q)) {
                        const prefs = (af.preferred_locations || []).map(x => x.toLowerCase());
                        chosen = options.find(o => prefs.some(x => x && o.label.toLowerCase().includes(x)));
                        if (!chosen && af.relocation_willingness) {
                            chosen = options.find(o => o.label.toLowerCase() === String(af.relocation_willingness).toLowerCase());
                        }
                    } else if (/experience|years|\bexp\b/.test(q)) {
                        let target = Number(af.total_experience);
                        let matched = false;
                        for (const kw in expMap) {
                            if (q.includes(kw)) {
                                target = Number(expMap[kw]);
                                matched = true;
                                break;
                            }
                        }
                        if (Number.isFinite(target) &&
                            (matched || /\b(total|overall|cumulative|relevant|professional)\b/.test(q))) {
                            const parsed = options.map(o => {
                                const nums = (o.label.match(/\d+(\.\d+)?/g) || []).map(Number);
                                if (!nums.length) return null;
                                const lo = nums[0];
                                const hi = /\+/.test(o.label) && nums.length === 1 ? Infinity :
                                    nums.length > 1 ? nums[1] : nums[0];
                                return {o, lo, hi};
                            }).filter(Boolean);
                            chosen = parsed.find(x => x.lo <= target && target <= x.hi)?.o || null;
                        }
                    } else if (/notice/.test(q) && /negotia/.test(q)) {
                        const answer = af.notice_period_negotiable;
                        if (answer !== undefined && answer !== null && answer !== '') {
                            chosen = options.find(o => o.label.toLowerCase() === String(answer).toLowerCase());
                        }
                    } else {
                        const configured = af.radio_answers || {};
                        const answer = configured[question] ?? configured[q];
                        if (answer !== undefined && answer !== null && answer !== '') {
                            chosen = options.find(o => o.label.toLowerCase() === String(answer).toLowerCase());
                        }
                    }

                    if (chosen) {
                        chosen.target.click();
                        answered.push({question: question.slice(0, 120), answer: chosen.label});
                    } else {
                        unanswered.push(question.slice(0, 120) || 'Unlabelled radio question');
                    }
                });

                return {answered, unanswered};
            }""", {"af": af, "expMap": exp_map})

            for a in radio_result["answered"]:
                qa_log.append({"question": a["question"], "answer": a["answer"], "type": "radio"})

            if radio_result["unanswered"]:
                return {
                    "success": False,
                    "needs_review": True,
                    "error": "Manual review required for radio questions: " + "; ".join(radio_result["unanswered"]),
                    "qa_log": qa_log,
                }
            for a in answered_radios:
                qa_log.append({"question": a["question"], "answer": a["answer"], "type": "radio"})

            # --- <select> dropdown questions ---
            # LinkedIn's server-driven apply flow renders many screening
            # questions as native selects left on a "Select an option"
            # placeholder. They're required, so leaving them unset silently
            # blocks the Review/Submit step forever.
            selects = await page.evaluate("""() => {
                const modal = (document.querySelector('dialog') || document.querySelector('[role="dialog"]'));
                if (!modal) return [];
                return Array.from(modal.querySelectorAll('select')).filter(s => s.offsetParent !== null).map(s => {
                    let label = s.getAttribute('aria-label') || '';
                    if (!label && s.id) {
                        const lbl = modal.querySelector('label[for="' + s.id + '"]');
                        if (lbl) label = lbl.textContent.trim();
                    }
                    if (!label) {
                        const p = s.closest('div');
                        if (p && p.previousElementSibling) label = p.previousElementSibling.textContent.trim();
                    }
                    return {
                        id: s.id, label: label,
                        value: s.value,
                        options: Array.from(s.options).map(o => o.text),
                    };
                });
            }""")
            placeholders = {"", "-", "select an option", "please select", "choose an option"}
            unanswered_selects = []
            for s in selects:
                if (s.get("value") or "").strip().lower() not in placeholders:
                    continue
                if not s.get("label"):
                    unanswered_selects.append("Unlabelled dropdown")
                    continue
                choice = _classify_linkedin_select(s["label"], s["options"], af, exp_map, cfg)
                if not choice:
                    unanswered_selects.append(s["label"][:120])
                    continue
                try:
                    await modal.locator(f'[id="{s["id"]}"]').select_option(label=choice)
                    qa_log.append({"question": s["label"][:120], "answer": choice, "type": "select"})
                except Exception as exc:
                    logger.warning("LinkedIn: failed to set select %r: %s", s["label"][:60], exc)
                    unanswered_selects.append(s["label"][:120])

            if unanswered_selects:
                return {
                    "success": False,
                    "needs_review": True,
                    "error": "Manual review required for dropdown questions: " + "; ".join(unanswered_selects),
                    "qa_log": qa_log,
                }

            await page.wait_for_timeout(500)

            # --- Advance: Next / Review / Submit application ---
            # Match on visible text OR aria-label. get_by_role(name=...)
            # matches the ACCESSIBLE name, which here is the aria-label
            # ("Continue to next step") rather than the visible text
            # ("Next"), so exact-matching the visible label found nothing.
            # Submit is checked first so we never click past it.
            advanced = await page.evaluate("""() => {
                const modal = (document.querySelector('dialog') || document.querySelector('[role="dialog"]'));
                if (!modal) return null;
                const els = Array.from(modal.querySelectorAll('button, [role="button"]'))
                    .filter(e => e.offsetParent !== null && !e.disabled);
                const match = (e, textRe, ariaRe) => {
                    const t = (e.textContent || '').trim().toLowerCase();
                    const a = (e.getAttribute('aria-label') || '').trim().toLowerCase();
                    return textRe.test(t) || ariaRe.test(a);
                };
                const submit = els.find(e => match(e, /^submit application$/, /^submit application/));
                if (submit) { submit.click(); return 'submit'; }
                const review = els.find(e => match(e, /^review$/, /^review your application/));
                if (review) { review.click(); return 'review'; }
                const next = els.find(e => match(e, /^next$/, /^continue to next step/));
                if (next) { next.click(); return 'next'; }
                return null;
            }""")

            if advanced == "submit":
                await page.wait_for_timeout(4000)
                confirmation_text = ""
                try:
                    confirmation_text = (await page.locator("body").inner_text()).lower()
                except Exception:
                    pass

                confirmed_phrases = (
                    "application sent",
                    "application submitted",
                    "your application was sent",
                    "application has been sent",
                )
                if any(phrase in confirmation_text for phrase in confirmed_phrases):
                    return {
                        "success": True,
                        "confirmation": "LinkedIn displayed an application submission confirmation.",
                        "qa_log": qa_log,
                    }

                return {
                    "success": False,
                    "submission_uncertain": True,
                    "error": "LinkedIn Submit was clicked, but confirmation was not detected. Check your LinkedIn application activity before retrying.",
                    "qa_log": qa_log,
                }
            elif advanced is None:
                break
            await page.wait_for_timeout(2000)

        # The loop exited without ever reaching a submit confirmation â€” the
        # application was never actually sent, so this must not be reported
        # as success (that would falsely mark it "applied" in the tracker
        # DB and block any future retry).
        return {
            "success": False,
            "error": f"LinkedIn apply flow did not complete â€” stuck before submit (answered {len(qa_log)} questions)",
            "qa_log": qa_log,
        }
    except Exception as exc:
        return {"success": False, "error": str(exc)}


async def _naukri_login(page: Page, cfg: AppConfig) -> bool:
    """Log in to Naukri inline if not already authenticated."""
    creds = cfg.credentials.get("naukri", {})
    email = creds.get("email", "")
    password = creds.get("password", "")
    if not email or not password:
        return False

    # Click "Login to apply" if visible
    login_btn = await page.query_selector("button#login-apply-button")
    if not login_btn or not await login_btn.is_visible():
        return True  # already logged in

    await login_btn.click()
    await page.wait_for_timeout(2000)

    # Fill login form
    email_input = await page.query_selector(
        "input[type='email'], input[placeholder*='Email'], input[id*='usernameField']"
    )
    pass_input = await page.query_selector(
        "input[type='password'], input[placeholder*='Password'], input[id*='passwordField']"
    )
    if email_input and pass_input:
        await email_input.fill(email)
        await pass_input.fill(password)
        submit = await page.query_selector(
            "button[type='submit'], button[class*='loginButton'], button:has-text('Login')"
        )
        if submit:
            await submit.click()
            await page.wait_for_timeout(4000)
            logger.info("Naukri: login submitted")
    return True


async def _apply_naukri(page: Page, cfg: AppConfig, cover_note: str) -> dict[str, Any]:
    """Apply on Naukri.com."""
    apply_started = False
    try:
        # Check if logged in â€” if "Login to apply" is visible, log in first
        login_btn = await page.query_selector("button#login-apply-button")
        if login_btn and await login_btn.is_visible():
            logged_in = await _naukri_login(page, cfg)
            if not logged_in:
                return {"success": False, "error": "Naukri login failed â€” check credentials in config.json"}
            # Reload the job page after login
            await page.reload(wait_until="domcontentloaded")
            await page.wait_for_timeout(3000)

        # Check if this is an external-apply job â€” skip without clicking
        is_external = await page.evaluate('''() => {
            const extBtn = document.querySelector('button#company-site-button');
            return !!(extBtn && extBtn.offsetParent !== null);
        }''')
        if is_external:
            return {"success": False, "error": "External apply (company site) â€” skipped"}

        # Click the direct Apply button only
        clicked = await page.evaluate('''() => {
            const btn = document.querySelector('button#apply-button, button.apply-button');
            if (btn) {
                btn.scrollIntoView();
                btn.click();
                return true;
            }
            return false;
        }''')

        if not clicked:
            return {"success": False, "error": "No direct apply button found"}

        # From this point, an unexpected error must not trigger an automatic retry.
        apply_started = True
        await page.wait_for_timeout(3000)

        # --- Naukri chatbot / multi-step apply loop ---
        # Naukri chatbot uses:
        #   - contenteditable div (class="textArea") for text answers (NOT <input>)
        #   - radio buttons (class="ssrc__radio") for choice answers
        #   - div.sendMsg "Save" (NOT <button>) to submit each answer
        #   - input.chatbot_Uploader[type=file] for resume upload
        af = cfg.autofill or {}
        # Sort longest-keyword-first so specific skills (e.g. "azure devops")
        # are matched before shorter substrings they contain (e.g. "devops").
        exp_map = dict(
            sorted(
                ((k.lower(), v) for k, v in af.get("experience", {}).items()),
                key=lambda kv: -len(kv[0]),
            )
        )
        qa_log: list[dict[str, str]] = []
        answered = 0

        for step in range(15):
            await page.wait_for_timeout(2000)

            # Check if we're done â€” multiple success indicators
            text = (await page.inner_text("body")).lower()
            if "already applied" in text:
                return {
                    "success": False,
                    "already_applied": True,
                    "confirmation": "Already applied to this job on Naukri",
                    "qa_log": qa_log,
                }
            if any(kw in text for kw in (
                "application submitted",
                "applied successfully",
                "thank you for applying",
                "we have received your application",
                "your application has been sent",
                "successfully applied",
            )):
                return {
                    "success": True,
                    "confirmation": f"Naukri application submitted (answered {answered} questions)",
                    "qa_log": qa_log,
                }

            # Check if chatbot is closed or no more interactive elements
            chatbot_open = await page.evaluate("""() => {
                const wrapper = document.querySelector('div.chatbot_DrawerContentWrapper');
                if (!wrapper) return false;
                if (wrapper.offsetParent === null) return false;
                // Any interactive element?
                const ce = wrapper.querySelector('div[contenteditable="true"]');
                const radio = wrapper.querySelector('input[type="radio"]');
                const textInput = wrapper.querySelector('input[type="text"], input[type="number"], textarea');
                const file = wrapper.querySelector('input[type="file"]');
                return !!(ce || radio || textInput || file);
            }""")
            if step > 0 and not chatbot_open:
                return {
                    "success": False,
                    "submission_uncertain": True,
                    "needs_review": True,
                    "error": (
                        "Naukri chatbot closed without explicit submission "
                        "confirmation. Check Naukri application activity manually."
                    ),
                    "qa_log": qa_log,
                }

            # --- Read the LAST chatbot question only ---
            question = await page.evaluate("""() => {
                // Get only the last bot message (the current question)
                const botItems = document.querySelectorAll('li.botItem');
                if (botItems.length === 0) return '';
                const lastBot = botItems[botItems.length - 1];
                const span = lastBot.querySelector('span');
                return span ? span.textContent.trim().toLowerCase() : lastBot.textContent.trim().toLowerCase();
            }""")
            logger.info("Naukri chatbot step %d Q: %s", step + 1, question[:60])

            # === 1) RADIO BUTTONS (ssrc__radio) ===
            has_radios = await page.evaluate("""() => {
                return document.querySelectorAll('input[type="radio"]').length > 0 &&
                    Array.from(document.querySelectorAll('input[type="radio"]')).some(r => r.offsetParent !== null);
            }""")

            if has_radios:
                import re as _re

                options = await page.evaluate("""() => {
                    return Array.from(document.querySelectorAll('input[type="radio"]'))
                        .filter(r => r.offsetParent !== null)
                        .map(r => {
                            const label = document.querySelector('label[for="' + r.id + '"]');
                            const parentLabel = r.closest('label');
                            return {
                                value: r.value || '',
                                label: (label || parentLabel)?.textContent?.trim() || r.value || ''
                            };
                        });
                }""")

                chosen_index = None
                normalized_question = question.lower()

                # Case 1: Overall/total experience only.
                is_overall_exp = (
                    any(term in normalized_question for term in (
                        "total experience", "overall experience",
                        "professional experience", "work experience"
                    ))
                    and not any(term in normalized_question for term in (
                        "relevant", "specific", "python", "machine learning",
                        "deep learning", "cloud", "years in", "experience in"
                    ))
                )

                if is_overall_exp:
                    target = float(af.get("total_experience", 0) or 0)

                    for i, option in enumerate(options):
                        label = str(option.get("label", "")).lower()
                        nums = [
                            float(x) for x in
                            _re.findall(r"(?<![a-z])\d+(?:\.\d+)?", label)
                        ]

                        if len(nums) >= 2 and nums[0] <= target <= nums[1]:
                            chosen_index = i
                            break

                        if len(nums) == 1:
                            if "+" in label or "above" in label or "more" in label:
                                if target >= nums[0]:
                                    chosen_index = i
                                    break
                            elif abs(target - nums[0]) < 0.01:
                                chosen_index = i
                                break

                # Case 2: Preferred location, not relocation willingness.
                is_location_question = (
                    any(term in normalized_question for term in (
                        "preferred location", "preferred locations",
                        "preferred city", "work location", "job location"
                    ))
                    and not any(term in normalized_question for term in (
                        "relocate", "willing", "move to"
                    ))
                )

                # Case 3: Relocation willingness from verified profile.
                is_relocation_question = (
                    "relocat" in normalized_question
                    or "willing to move" in normalized_question
                )

                if chosen_index is None and is_relocation_question:
                    willingness = str(
                        af.get("relocation_willingness", "")
                    ).strip().lower()

                    if willingness:
                        chosen_index = _match_single_choice_answer(
                            options, willingness
                        )

                if chosen_index is None and is_location_question:
                    preferred = [
                        str(x).strip().lower()
                        for x in af.get("preferred_locations", [])
                    ]

                    for i, option in enumerate(options):
                        label = str(option.get("label", "")).strip().lower()
                        value = str(option.get("value", "")).strip().lower()
                        for location in preferred:
                            if location and (
                                label == location or value == location
                                or location in label
                            ):
                                chosen_index = i
                                break
                        if chosen_index is not None:
                            break

                if chosen_index is None:
                    return {
                        "success": False,
                        "needs_review": True,
                        "error": "No verified answer for this Naukri radio question. Application paused for manual review.",
                        "question": question,
                        "options": options,
                        "qa_log": qa_log,
                    }

                clicked = await page.evaluate("""(index) => {
                    const radios = Array.from(
                        document.querySelectorAll('input[type="radio"]')
                    ).filter(r => r.offsetParent !== null);

                    const radio = radios[index];
                    if (!radio || radio.disabled) return false;

                    const label = document.querySelector(
                        'label[for="' + radio.id + '"]'
                    );
                    if (label && label.offsetParent !== null) {
                        label.click();
                    } else {
                        radio.click();
                    }

                    return radio.checked;
                }""", chosen_index)

                if not clicked:
                    return {
                        "success": False,
                        "needs_review": True,
                        "error": "Naukri radio option could not be selected. Application paused.",
                        "question": question,
                        "qa_log": qa_log,
                    }

                selected = options[chosen_index].get("label", "")
                answered += 1
                qa_log.append({
                    "question": question[:120],
                    "answer": selected,
                    "type": "radio",
                })
                logger.info(
                    "Naukri: selected verified radio answer for Q: %s -> %s",
                    question[:60], selected[:60],
                )

            # === 2) CONTENTEDITABLE DIV (Naukri chatbot text input) ===
            has_contenteditable = await page.evaluate("""() => {
                const ce = document.querySelector('div[contenteditable="true"].textArea, div[contenteditable="true"][data-placeholder]');
                return !!(ce && ce.offsetParent !== null);
            }""")

            if has_contenteditable:
                import re as _re
                value = _classify_linkedin_text_answer(
                    question, af, exp_map, cfg
                )

                # Naukri-specific verified relocation answer.
                if value in (None, "") and (
                    "relocat" in question.lower()
                    or "willing to move" in question.lower()
                ):
                    value = af.get("relocation_willingness")

                # Do not claim experience in an unconfigured named technology.
                if _re.search(r"experience|years|\\byear\\b", question):
                    matched_skill = any(
                        key and key in question for key in exp_map
                    )
                    subject_match = _re.search(
                        r"\\b(?:with|in|using|as an?)\\s+([a-z0-9 .+#/&-]{2,40})",
                        question,
                    )
                    if subject_match and not matched_skill:
                        subject = subject_match.group(1)
                        subject = _re.sub(
                            r"\\b(years?|yrs?|experience|exp|do|you|have|the|a|an)\\b",
                            " ",
                            subject,
                        )
                        subject = _re.sub(r"\\s+", " ", subject).strip()
                        generic = {
                            "", "this role", "role", "similar role", "field",
                            "this field", "industry", "this industry", "domain",
                            "this domain", "it", "software", "technology",
                            "tech", "same", "this", "total",
                        }
                        if subject not in generic:
                            value = None

                if value in (None, ""):
                    return {
                        "success": False,
                        "needs_review": True,
                        "error": "No verified configured answer for this Naukri question. Application paused.",
                        "question": question,
                        "qa_log": qa_log,
                    }

                ce_el = await page.query_selector(
                    'div[contenteditable="true"].textArea, div[contenteditable="true"][data-placeholder]'
                )
                if not ce_el:
                    return {
                        "success": False,
                        "needs_review": True,
                        "error": "Naukri answer field disappeared before entry.",
                        "question": question,
                        "qa_log": qa_log,
                    }

                await ce_el.click()
                await page.wait_for_timeout(300)
                await page.keyboard.press("Control+a")
                await page.keyboard.press("Meta+a")
                await page.keyboard.press("Delete")
                await page.keyboard.type(str(value), delay=50)
                await page.wait_for_timeout(500)

                answered += 1
                qa_log.append({
                    "question": question[:120],
                    "answer": str(value),
                    "type": "text",
                })
                logger.info(
                    "Naukri: entered configured answer for Q: %s",
                    question[:60],
                )

            # === 3) STANDARD TEXT INPUTS (fallback for non-chatbot forms) ===
            elif not has_radios:
                await _autofill_fields(page, cfg)

            # === 4) RESUME UPLOAD â€” only when question asks for it ===
            if cfg.resume_exists and any(w in question for w in ("resume", "cv", "upload", "attach")):
                uploaded = await _upload_resume(page, cfg.resume_path)
                if uploaded:
                    answered += 1

            await page.wait_for_timeout(1000)

            # === 5) CLICK SAVE ===
            # Naukri chatbot Save is: <div class="send"><div class="sendMsg">Save</div></div>
            # The parent div has "disabled" class until input has text.
            # First remove disabled class, then click.
            save_clicked = False
            save_locator = (
                page.locator("div.sendMsg")
                .filter(has_text="Save")
                .first
            )

            try:
                if await save_locator.count() > 0 and await save_locator.is_visible():
                    is_disabled = await save_locator.evaluate("""el => {
                        const container = el.closest(
                            'div.send, div[class*="sendMsgbtn_container"]'
                        );

                        const disabled = node => (
                            node.classList.contains('disabled') ||
                            node.hasAttribute('disabled') ||
                            node.getAttribute('aria-disabled') === 'true'
                        );

                        return disabled(el) || (
                            container ? disabled(container) : false
                        );
                    }""")

                    if not is_disabled:
                        await save_locator.click(timeout=5000)
                        save_clicked = True

            except Exception as exc:
                logger.warning("Naukri Save click failed: %s", exc)

            if save_clicked:
                logger.info("Naukri: clicked %s", save_clicked)
            else:
                # The Save control may disappear because Naukri has
                # already advanced or completed the application flow.
                # Check the resulting page before classifying the attempt.
                await page.wait_for_timeout(1500)
                final_text = (await page.inner_text("body")).lower()

                if "already applied" in final_text:
                    return {
                        "success": False,
                        "already_applied": True,
                        "confirmation": "Naukri indicates this job was already applied.",
                        "qa_log": qa_log,
                    }

                confirmed_phrases = (
                    "application submitted",
                    "applied successfully",
                    "thank you for applying",
                    "we have received your application",
                    "your application has been sent",
                    "successfully applied",
                )

                if any(phrase in final_text for phrase in confirmed_phrases):
                    return {
                        "success": True,
                        "confirmation": (
                            "Naukri displayed an explicit application "
                            "submission confirmation after the Save control disappeared."
                        ),
                        "qa_log": qa_log,
                    }

                return {
                    "success": False,
                    "needs_review": True,
                    "submission_uncertain": True,
                    "error": (
                        "Naukri Save control was missing, hidden, or disabled, "
                        "and no explicit submission confirmation was detected. "
                        "Check Naukri application activity before retrying."
                    ),
                    "question": question,
                    "qa_log": qa_log,
                }

        # Final check
        text = (await page.inner_text("body")).lower()
        if "already applied" in text:
            return {
                "success": False,
                "already_applied": True,
                "confirmation": "Already applied to this job on Naukri",
                "qa_log": qa_log,
            }

        if any(phrase in text for phrase in (
            "application submitted",
            "applied successfully",
            "thank you for applying",
            "we have received your application",
            "your application has been sent",
            "successfully applied",
        )):
            return {
                "success": True,
                "confirmation": f"Naukri application submitted (answered {answered} questions)",
                "qa_log": qa_log,
            }

        return {
            "success": False,
            "submission_uncertain": True,
            "needs_review": True,
            "error": (
                "Naukri flow ended without explicit submission confirmation. "
                "Check application activity manually."
            ),
            "qa_log": qa_log,
        }
    except Exception as exc:
        if apply_started:
            return {
                "success": False,
                "submission_uncertain": True,
                "needs_review": True,
                "error": (
                    f"Naukri apply flow raised an exception after Apply was clicked: {exc}. "
                    "Check Naukri application activity before retrying."
                ),
            }
        return {"success": False, "error": str(exc)}


async def _apply_wellfound(page: Page, cfg: AppConfig, cover_note: str) -> dict[str, Any]:
    """Apply on Wellfound."""
    try:
        apply_btn = await page.query_selector(
            "button[data-test='apply-button'], button[class*='apply'], a[class*='apply']"
        )
        if not apply_btn:
            return {"success": False, "error": "Apply button not found on Wellfound"}

        await apply_btn.click()
        await page.wait_for_timeout(2000)

        # Cover note
        if cover_note:
            textarea = await page.query_selector(
                "textarea[name*='cover'], textarea[placeholder*='cover'], textarea[data-test='cover-letter']"
            )
            if textarea:
                await textarea.fill(cover_note)

        # Upload resume
        file_input = await page.query_selector("input[type='file']")
        if file_input and cfg.resume_exists:
            await file_input.set_input_files(cfg.resume_path)
            await page.wait_for_timeout(1000)

        # Submit
        submit_btn = await page.query_selector(
            "button[type='submit'], button[data-test='submit-application']"
        )
        if submit_btn:
            await submit_btn.click()
            await page.wait_for_timeout(2000)

        return {"success": True, "confirmation": "Wellfound application submitted"}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


async def _apply_indeed(page: Page, cfg: AppConfig, cover_note: str) -> dict[str, Any]:
    """Apply on Indeed."""
    try:
        apply_btn = await page.query_selector(
            "button#indeedApplyButton, button[class*='apply'], a[class*='apply']"
        )
        if not apply_btn:
            return {"success": False, "error": "Apply button not found on Indeed"}

        await apply_btn.click()
        await page.wait_for_timeout(2000)

        # Fill name
        name_input = await page.query_selector("input[name*='name'], input[id*='name']")
        if name_input:
            current = await name_input.input_value()
            if not current.strip():
                await name_input.fill(cfg.name)

        # Fill email
        email_input = await page.query_selector("input[name*='email'], input[type='email']")
        if email_input:
            current = await email_input.input_value()
            if not current.strip():
                await email_input.fill(cfg.email)

        # Fill phone
        phone_input = await page.query_selector("input[name*='phone'], input[id*='phone']")
        if phone_input:
            current = await phone_input.input_value()
            if not current.strip():
                await phone_input.fill(cfg.phone)

        # Upload resume
        file_input = await page.query_selector("input[type='file']")
        if file_input and cfg.resume_exists:
            await file_input.set_input_files(cfg.resume_path)
            await page.wait_for_timeout(1000)

        # Continue / Submit
        for _ in range(5):
            cont_btn = await page.query_selector(
                "button[id*='continue'], button[class*='continue'], button[type='submit']"
            )
            if cont_btn:
                label = (await cont_btn.inner_text()).lower()
                await cont_btn.click()
                await page.wait_for_timeout(1500)
                if "submit" in label:
                    return {"success": True, "confirmation": "Indeed application submitted"}
            else:
                break

        return {"success": True, "confirmation": "Indeed application flow completed"}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


async def _apply_hirist(page: Page, cfg: AppConfig, cover_note: str) -> dict[str, Any]:
    """Apply on Hirist.tech."""
    try:
        apply_btn = await page.query_selector(
            "button.apply-btn, button[class*='apply'], a.apply-btn"
        )
        if not apply_btn:
            return {"success": False, "error": "Apply button not found on Hirist"}

        await apply_btn.click()
        await page.wait_for_timeout(2000)

        # Upload resume
        file_input = await page.query_selector("input[type='file']")
        if file_input and cfg.resume_exists:
            await file_input.set_input_files(cfg.resume_path)
            await page.wait_for_timeout(1000)

        # Submit
        submit_btn = await page.query_selector("button[type='submit'], button.submit")
        if submit_btn:
            await submit_btn.click()
            await page.wait_for_timeout(2000)

        return {"success": True, "confirmation": "Hirist application submitted"}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


async def _apply_glassdoor(page: Page, cfg: AppConfig, cover_note: str) -> dict[str, Any]:
    """Apply on Glassdoor."""
    try:
        # Glassdoor has "Easy Apply" and "Apply on employer site"
        # Only do Easy Apply
        easy_btn = await page.query_selector(
            "button[data-test='applyButton']:has-text('Easy Apply'), "
            "button[class*='EasyApply'], "
            "button:has-text('Easy Apply')"
        )
        if not easy_btn:
            # Check if it's an external apply
            ext_btn = await page.query_selector(
                "button:has-text('Apply on employer site'), "
                "a:has-text('Apply on employer site')"
            )
            if ext_btn:
                return {"success": False, "error": "External apply (employer site) â€” skipped"}
            return {"success": False, "error": "No Easy Apply button found on Glassdoor"}

        await easy_btn.click()
        await page.wait_for_timeout(3000)

        # Auto-fill form fields
        filled = await _autofill_fields(page, cfg)

        # Upload resume if prompted
        if cfg.resume_exists:
            await _upload_resume(page, cfg.resume_path)

        # Multi-step: click Next/Submit up to 5 times
        for _ in range(5):
            text = (await page.inner_text("body")).lower()
            if "application submitted" in text or "applied" in text:
                return {"success": True, "confirmation": "Glassdoor Easy Apply submitted"}

            await _autofill_fields(page, cfg)
            if cfg.resume_exists:
                await _upload_resume(page, cfg.resume_path)

            submit = await page.query_selector(
                "button:has-text('Submit'), button:has-text('Next'), "
                "button:has-text('Continue'), button[type='submit']"
            )
            if submit and await submit.is_visible():
                await submit.click()
                await page.wait_for_timeout(2500)
            else:
                break

        return {"success": True, "confirmation": f"Glassdoor apply completed (autofilled {filled} fields)"}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


async def _apply_instahyre(page: Page, cfg: AppConfig, cover_note: str) -> dict[str, Any]:
    """Apply on Instahyre â€” mostly one-click 'Apply' or 'Interested'."""
    try:
        apply_btn = await page.query_selector(
            "button:has-text('Apply'), button:has-text('Interested'), "
            "button[class*='apply'], a[class*='apply'], "
            "button:has-text('I am interested')"
        )
        if not apply_btn:
            return {"success": False, "error": "Apply button not found on Instahyre"}

        await apply_btn.click()
        await page.wait_for_timeout(3000)

        # Auto-fill any form that appears
        filled = await _autofill_fields(page, cfg)

        # Upload resume if prompted
        if cfg.resume_exists:
            await _upload_resume(page, cfg.resume_path)

        # Click submit/confirm if present
        for _ in range(3):
            submit = await page.query_selector(
                "button:has-text('Submit'), button:has-text('Confirm'), "
                "button:has-text('Apply'), button[type='submit']"
            )
            if submit and await submit.is_visible():
                await submit.click()
                await page.wait_for_timeout(2000)
                await _autofill_fields(page, cfg)
            else:
                break

        text = (await page.inner_text("body")).lower()
        if "applied" in text or "application" in text or "interested" in text:
            return {"success": True, "confirmation": "Instahyre application submitted"}

        return {"success": True, "confirmation": f"Instahyre apply completed (autofilled {filled} fields)"}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


async def _apply_cutshort(page: Page, cfg: AppConfig, cover_note: str) -> dict[str, Any]:
    """Apply on Cutshort â€” one-click 'Apply' with optional questions."""
    try:
        apply_btn = await page.query_selector(
            "button:has-text('Apply'), button[class*='apply'], "
            "a:has-text('Apply'), button:has-text('I\\'m interested')"
        )
        if not apply_btn:
            return {"success": False, "error": "Apply button not found on Cutshort"}

        await apply_btn.click()
        await page.wait_for_timeout(3000)

        # Auto-fill any form that appears
        filled = await _autofill_fields(page, cfg)

        # Upload resume if prompted
        if cfg.resume_exists:
            await _upload_resume(page, cfg.resume_path)

        # Multi-step: submit through any questionnaire
        for _ in range(5):
            text = (await page.inner_text("body")).lower()
            if "applied" in text or "application submitted" in text:
                return {"success": True, "confirmation": "Cutshort application submitted"}

            await _autofill_fields(page, cfg)
            if cfg.resume_exists:
                await _upload_resume(page, cfg.resume_path)

            submit = await page.query_selector(
                "button:has-text('Submit'), button:has-text('Next'), "
                "button:has-text('Apply'), button[type='submit']"
            )
            if submit and await submit.is_visible():
                await submit.click()
                await page.wait_for_timeout(2500)
            else:
                break

        return {"success": True, "confirmation": f"Cutshort apply completed (autofilled {filled} fields)"}
    except Exception as exc:
        return {"success": False, "error": str(exc)}


PLATFORM_APPLYERS = {
    "linkedin": _apply_linkedin,
    "naukri": _apply_naukri,
    "wellfound": _apply_wellfound,
    "indeed": _apply_indeed,
    "hirist": _apply_hirist,
    "glassdoor": _apply_glassdoor,
    "instahyre": _apply_instahyre,
    "cutshort": _apply_cutshort,
}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

async def apply_job(
    job_url: str,
    platform: str,
    cover_note: str = "",
    job_title: str = "",
    company: str = "",
    match_score: float = 0.0,
) -> dict[str, Any]:
    """
    Automate a single job application.
    Returns {success, error?, confirmation?}.
    """
    platform = platform.lower().strip()
    if platform not in PLATFORM_APPLYERS:
        return {"success": False, "error": f"Unsupported platform: {platform}"}

    cfg = load_config()
    if not cfg.resume_exists:
        return {
            "success": False,
            "error": "Resume file not found. Set 'resume_path' in ~/.job-apply-mcp/config.json",
        }

    async with async_playwright() as pw:
        # LinkedIn needs persistent browser profile for auth
        if platform == "linkedin":
            profile_dir = str(BROWSER_PROFILES_DIR / "linkedin-edge")
            Path(profile_dir).mkdir(parents=True, exist_ok=True)
            context = await pw.chromium.launch_persistent_context(
                profile_dir,
                channel="msedge",
                headless=False,
                viewport={"width": 1280, "height": 800},
                locale="en-IN",
                timezone_id="Asia/Kolkata",
            )
            page = context.pages[0] if context.pages else await context.new_page()
            is_persistent = True

            # Navigate directly to the job posting â€” confirmed working
            # reliably via live testing. The previous search-page-with-
            # currentJobId redirect was unnecessary and made the Easy
            # Apply button/modal detection unreliable.
            await page.goto(job_url, wait_until="domcontentloaded", timeout=30_000)
            await page.wait_for_timeout(3000)
        else:
            browser = await pw.firefox.launch(headless=False)
            context = await browser.new_context(
                user_agent=get_user_agent(),
                viewport={"width": 1280, "height": 800},
                locale="en-IN",
                timezone_id="Asia/Kolkata",
                ignore_https_errors=True,
            )
            await load_cookies(context, platform)
            page = await context.new_page()
            is_persistent = False

            await page.goto(job_url, wait_until="domcontentloaded", timeout=30_000)
            await page.wait_for_timeout(3000)

        if await _detect_captcha(page):
            await context.close() if is_persistent else await browser.close()
            return {
                "success": False,
                "error": (
                    f"CAPTCHA detected on {platform}. "
                    "Please run save_session to log in manually, then retry."
                ),
                "captcha": True,
            }

        applyer = PLATFORM_APPLYERS[platform]
        result = await applyer(page, cfg, cover_note)

        # Save cookies after apply (non-LinkedIn only)
        if not is_persistent:
            try:
                await save_cookies_from_context(context, platform)
            except Exception:
                pass

        if is_persistent:
            await context.close()
        else:
            await browser.close()

    # Track in DB
    if result.get("already_applied"):
        status = "already_applied"
    elif result.get("submission_uncertain"):
        status = "submission_uncertain"
    elif result.get("needs_review"):
        status = "needs_review"
    elif result.get("success"):
        status = "applied"
    else:
        status = "failed"
    try:
        record_application(
            job_title=job_title or "Unknown",
            company=company or "Unknown",
            platform=platform,
            job_url=job_url,
            status=status,
            confirmation=result.get("confirmation"),
            cover_note=cover_note or None,
            match_score=match_score,
        )
    except Exception as exc:
        logger.warning("Failed to record application: %s", exc)

    return result


async def _apply_in_tab(
    context,
    job_url: str,
    platform: str,
    cfg: AppConfig,
    cover_note: str = "",
) -> dict[str, Any]:
    """Apply to a single job using a new tab in an existing browser context."""
    page = await context.new_page()
    try:
        # Navigate directly to the job posting for all platforms, including
        # LinkedIn â€” confirmed reliable via live testing (see apply_job).
        await page.goto(job_url, wait_until="domcontentloaded", timeout=25_000)
        await page.wait_for_timeout(2000 if platform != "linkedin" else 3000)

        if await _detect_captcha(page):
            return {"success": False, "error": "CAPTCHA detected", "captcha": True}

        applyer = PLATFORM_APPLYERS.get(platform)
        if not applyer:
            return {"success": False, "error": f"Unsupported platform: {platform}"}

        return await applyer(page, cfg, cover_note)
    except Exception as exc:
        return {"success": False, "error": str(exc)}
    finally:
        try:
            await page.close()
        except Exception as close_exc:
            logger.warning("Could not close job tab: %s", close_exc)


async def bulk_apply(
    jobs: list[dict[str, Any]],
    max_applications: int = 10,
    dry_run: bool = True,
    max_per_company: int | None = 2,
    company_window_days: int = 1,
) -> dict[str, Any]:
    """
    Apply to multiple jobs using a SINGLE browser session for speed.
    Delay between applications is 5-15 seconds.

    *max_per_company* caps how many roles go to one company (default 2).
    Staffing firms repost near-identical roles under separate URLs, so
    without a cap one recruiter can receive several applications, which
    reads as spam. The count is seeded from applications already recorded
    in the last *company_window_days* days, so the cap holds across
    consecutive batches rather than resetting each run. Pass None to
    disable.
    """
    applied: list[dict[str, Any]] = []
    preview: list[dict[str, Any]] = []
    already_applied: list[dict[str, Any]] = []
    manual_review: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    tracking_errors: list[dict[str, Any]] = []

    # Pre-filter before launching browser
    avoid_companies = [c.strip().lower() for c in load_config().autofill.get("avoid_companies", []) if c.strip()]
    per_company: dict[str, int] = {}
    to_apply: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    for job in jobs:
        if job.get("experience_verified") is False:
            manual_review.append({
                **job,
                "reason": (
                    "Naukri did not provide minimum/maximum experience. "
                    "Verify eligibility manually before applying."
                ),
            })
            continue

        if len(to_apply) + len(preview) >= max_applications:
            break
        url = job.get("apply_url", "")
        platform = job.get("platform", "")
        if not url or not platform:
            skipped.append({**job, "reason": "Missing URL or platform"})
            continue

        normalized_url = url.strip().rstrip("/").casefold()
        if normalized_url in seen_urls:
            skipped.append({
                **job,
                "reason": "Duplicate job URL in this batch",
            })
            continue

        if is_already_applied(url):
            skipped.append({**job, "reason": "Already applied"})
            continue
        company = job.get("company", "").strip().lower()
        if company and any(ac in company or company in ac for ac in avoid_companies):
            skipped.append({**job, "reason": "Current/previous employer â€” excluded"})
            continue
        if max_per_company is not None and company:
            if company not in per_company:
                # Seed from history so the cap spans batches, not just this one.
                per_company[company] = count_recent_applications_for_company(
                    job.get("company", ""), company_window_days
                )
            if per_company[company] >= max_per_company:
                skipped.append({
                    **job,
                    "reason": (
                        f"Company cap reached â€” already {per_company[company]} "
                        f"application(s) to this company in the last "
                        f"{company_window_days}d (max {max_per_company})"
                    ),
                })
                continue
        seen_urls.add(normalized_url)

        # Count before the dry_run branch so a preview reflects the same
        # selection a real run would make.
        if company:
            per_company[company] = per_company.get(company, 0) + 1
        if dry_run:
            preview.append({**job, "dry_run": True})
            continue
        to_apply.append(job)

    if not to_apply or dry_run:
        # Nothing to actually apply to, or dry run already handled above
        pass
    else:
        cfg = load_config()
        if not cfg.resume_exists:
            skipped.extend({
                **job,
                "reason": "Resume not found; application was not attempted",
            } for job in to_apply)

            return {
                "summary": {
                    "error": "Resume not found",
                    "total_processed": len(skipped),
                    "ready_to_apply": 0,
                    "applied": 0,
                    "already_applied": 0,
                    "manual_review": len(manual_review),
                    "skipped": len(skipped),
                    "failed": 0,
                    "tracking_errors": 0,
                    "dry_run": dry_run,
                },
                "preview": preview,
                "applied": applied,
                "already_applied": already_applied,
                "manual_review": manual_review,
                "skipped": skipped,
                "failed": failed,
                "tracking_errors": tracking_errors,
            }

        # Split jobs: LinkedIn (persistent profile) vs others (shared context)
        linkedin_jobs = [j for j in to_apply if j.get("platform") == "linkedin"]
        other_jobs = [j for j in to_apply if j.get("platform") != "linkedin"]

        async def _process_job(context, job, idx, total):
            url = job["apply_url"]
            plat = job["platform"]
            title = job.get("title", "Unknown")
            company = job.get("company", "Unknown")
            logger.info("[%d/%d] Applying: %s @ %s", idx + 1, total, title, company)

            try:
                result = await _apply_in_tab(
                    context, url, plat, cfg, job.get("cover_note", ""),
                )
            except Exception as exc:
                # The browser or tab may have failed after submission began.
                # Never automatically retry an outcome we cannot verify.
                logger.exception("Unexpected batch error for %s @ %s", title, company)
                result = {
                    "success": False,
                    "submission_uncertain": True,
                    "needs_review": True,
                    "error": (
                        f"Unexpected processing error; submission state "
                        f"could not be verified: {exc}"
                    ),
                }

            if result.get("already_applied"):
                status = "already_applied"
                already_applied.append({**job, **result})
            elif result.get("submission_uncertain"):
                status = "submission_uncertain"
                manual_review.append({**job, **result})
            elif result.get("needs_review"):
                status = "needs_review"
                manual_review.append({**job, **result})
            elif result.get("success"):
                status = "applied"
                applied.append({**job, **result})
            else:
                status = "failed"
                failed.append({**job, **result})

            try:
                record_application(
                    job_title=title, company=company, platform=plat,
                    job_url=url, status=status,
                    confirmation=result.get("confirmation"),
                    cover_note=job.get("cover_note") or None,
                    match_score=job.get("match_score", 0),
                )
            except Exception as exc:
                logger.exception("Tracker write failed for %s @ %s", title, company)
                tracking_errors.append({
                    "job_title": title,
                    "company": company,
                    "job_url": url,
                    "status": status,
                    "error": str(exc),
                })

        async with async_playwright() as pw:
            # --- LinkedIn jobs: persistent browser profile ---
            if linkedin_jobs:
                li_ctx = None
                try:
                    profile_dir = str(BROWSER_PROFILES_DIR / "linkedin-edge")
                    Path(profile_dir).mkdir(parents=True, exist_ok=True)
                    li_ctx = await pw.chromium.launch_persistent_context(
                        profile_dir,
                        channel="msedge",
                        headless=False,
                        viewport={"width": 1280, "height": 800},
                        locale="en-IN",
                        timezone_id="Asia/Kolkata",
                    )
                except Exception as setup_exc:
                    logger.exception("LinkedIn browser startup failed")
                    for job in linkedin_jobs:
                        failed.append({
                            **job,
                            "error": (
                                f"Browser setup failed; application was not attempted: "
                                f"{setup_exc}"
                            ),
                        })

                if li_ctx is not None:
                    try:
                        for i, job in enumerate(linkedin_jobs):
                            await _process_job(li_ctx, job, i, len(linkedin_jobs))
                            if i < len(linkedin_jobs) - 1:
                                await asyncio.sleep(random.uniform(20, 30))
                    finally:
                        try:
                            await li_ctx.close()
                        except Exception as close_exc:
                            logger.warning(
                                "Could not close LinkedIn browser context: %s",
                                close_exc,
                            )

            # --- Other platform jobs: shared context ---
            if other_jobs:
                browser = None
                context = None
                platforms_loaded = set()
                setup_error = None

                try:
                    browser = await pw.firefox.launch(headless=False)
                    context = await browser.new_context(
                        user_agent=get_user_agent(),
                        viewport={"width": 1280, "height": 800},
                        locale="en-IN",
                        timezone_id="Asia/Kolkata",
                        ignore_https_errors=True,
                    )

                    for job in other_jobs:
                        platform_name = job.get("platform", "")
                        if platform_name and platform_name not in platforms_loaded:
                            await load_cookies(context, platform_name)
                            platforms_loaded.add(platform_name)
                except Exception as exc:
                    setup_error = exc
                    logger.exception("Shared browser setup or cookie loading failed")

                try:
                    if setup_error is not None:
                        for job in other_jobs:
                            failed.append({
                                **job,
                                "error": (
                                    f"Browser or cookie setup failed; "
                                    f"application was not attempted: {setup_error}"
                                ),
                            })
                    elif context is not None:
                        for i, job in enumerate(other_jobs):
                            await _process_job(context, job, i, len(other_jobs))
                            if i < len(other_jobs) - 1:
                                await asyncio.sleep(random.uniform(20, 30))

                        for platform_name in platforms_loaded:
                            try:
                                await save_cookies_from_context(context, platform_name)
                            except Exception as cookie_exc:
                                logger.warning(
                                    "Could not save cookies for %s: %s",
                                    platform_name,
                                    cookie_exc,
                                )
                finally:
                    if context is not None:
                        try:
                            await context.close()
                        except Exception as close_exc:
                            logger.warning(
                                "Could not close shared browser context: %s",
                                close_exc,
                            )
                    if browser is not None:
                        try:
                            await browser.close()
                        except Exception as close_exc:
                            logger.warning(
                                "Could not close Firefox browser: %s",
                                close_exc,
                            )

    return {
        "summary": {
            "total_processed": (
                len(applied) + len(preview) + len(already_applied)
                + len(manual_review) + len(skipped) + len(failed)
            ),
            "ready_to_apply": len(preview),
            "applied": len(applied),
            "already_applied": len(already_applied),
            "manual_review": len(manual_review),
            "skipped": len(skipped),
            "failed": len(failed),
            "tracking_errors": len(tracking_errors),
            "dry_run": dry_run,
        },
        "preview": preview,
        "applied": applied,
        "already_applied": already_applied,
        "manual_review": manual_review,
        "skipped": skipped,
        "failed": failed,
        "tracking_errors": tracking_errors,
    }

