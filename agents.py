from __future__ import annotations

from pathlib import Path
from datetime import datetime, date, timedelta
from decimal import Decimal, ROUND_HALF_UP
import re
import pandas as pd


ROOT = Path(__file__).parent
DATA = ROOT / "data"


AS_OF_DATE = date(2026, 11, 30)
_AI_CACHE_ONLY = True
_LLM_EVENTS = []
_PROGRESS_CALLBACK = None


def money(value):
    """Safely convert a monetary value to Decimal with two decimal places."""
    try:
        if value is None or pd.isna(value) or str(value).strip().casefold() in ("", "nan", "none"):
            return Decimal("0.00")
        cleaned = str(value).replace(",", "").replace("PKR", "").replace("USD", "").replace("$", "").replace("₨", "").strip()
        if cleaned.startswith("(") and cleaned.endswith(")"):
            cleaned = "-" + cleaned[1:-1]
        return Decimal(cleaned).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except Exception:
        return Decimal("0.00")


def _empty_frame(columns):
    return pd.DataFrame(columns=columns)


def _decimal_value(value, default=Decimal("0.00")):
    """Parse a monetary value without routing through binary floating point."""
    try:
        if value is None or pd.isna(value) or str(value).strip().casefold() in ("", "nan", "none"):
            return default
        cleaned = str(value).replace(",", "").replace("PKR", "").replace("USD", "").replace("$", "").replace("₨", "").strip()
        if cleaned.startswith("(") and cleaned.endswith(")"):
            cleaned = "-" + cleaned[1:-1]
        cleaned = re.sub(r"[^0-9.\-]", "", cleaned)
        if not cleaned:
            return default
        return Decimal(cleaned).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except Exception:
        return default


def _decimal_series(frame, column, default=Decimal("0.00")):
    if column not in frame:
        return pd.Series([default for _ in range(len(frame))], index=frame.index, dtype="object")
    return frame[column].apply(lambda value: _decimal_value(value, default))


def _decimal_sum(values):
    return sum((_decimal_value(value) for value in values), Decimal("0.00"))


def _decimal_median(values):
    ordered = sorted(_decimal_value(value) for value in values)
    if not ordered:
        return Decimal("0.00")
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / Decimal("2")


def load_sample_data():
    """Load the bundled sample CSVs and validate their canonical columns."""
    required_files = {
        "ap": ("ap_invoices.csv", [
            "invoice_no", "party_id", "party_name", "issue_date",
            "due_date", "currency", "subtotal", "tax_rate",
            "tax_amount", "total", "amount_paid_before_period"
        ]),
        "ar": ("ar_invoices.csv", [
            "invoice_no", "party_id", "party_name", "issue_date",
            "due_date", "currency", "subtotal", "tax_rate",
            "tax_amount", "total", "amount_paid_before_period"
        ]),
        "bank_pkr": ("bank_statement_pkr.csv", [
            "line_id", "date", "description", "reference",
            "debit", "credit", "balance", "currency"
        ]),
        "bank_usd": ("bank_statement_usd.csv", [
            "line_id", "date", "description", "reference",
            "debit", "credit", "balance", "currency"
        ]),
        "vendors": ("vendors.csv", [
            "party_id", "name", "iban", "approval_limit_pkr"
        ]),
        "customers": ("customers.csv", ["party_id", "name"]),
        "fx": ("fx_rates.csv", [
            "date", "from_currency", "to_currency", "rate"
        ]),
    }

    data = {}
    for key, (filename, required_columns) in required_files.items():
        path = DATA / filename
        if not path.exists():
            raise FileNotFoundError(f"Missing sample data file: {filename}")
        df = pd.read_csv(path)
        missing = set(required_columns) - set(df.columns)
        if missing:
            raise ValueError(f"{filename} is missing columns: {sorted(missing)}")
        data[key] = df

    data["pdf_dir"] = DATA / "ap_invoices_pdf"
    return data


def _log(audit, activity, agent, action, entity, rule, confidence, result):
    stamp = datetime.now().isoformat(timespec="seconds")
    audit_row = {
        "timestamp": stamp, "agent": agent, "action": action,
        "entity_id": str(entity), "rule_or_prompt": rule,
        "confidence": confidence, "result": result
    }
    activity_row = {"time": stamp, "agent": agent, "message": result}
    audit.append(audit_row)
    activity.append(activity_row)
    if callable(_PROGRESS_CALLBACK):
        try:
            _PROGRESS_CALLBACK(activity_row)
        except Exception:
            pass


def _safe_frame(data, key, columns):
    value = data.get(key) if isinstance(data, dict) else None
    if isinstance(value, pd.DataFrame):
        return value.copy()
    if value is None:
        return _empty_frame(columns)
    try:
        return pd.DataFrame(value)
    except Exception:
        return _empty_frame(columns)


def _text_series(frame, column, default=""):
    if column not in frame:
        return pd.Series(default, index=frame.index, dtype="object")
    return frame[column].fillna(default).astype(str).str.strip().replace({"nan": default, "None": default})


def _normalise_invoices(df, direction, vendors=None):
    """Defensively prepare the canonical invoice fields used by all agents."""
    x = df.copy() if isinstance(df, pd.DataFrame) else pd.DataFrame()
    tax_fields_present = all(col in x.columns for col in ["subtotal", "tax_rate", "tax_amount"])
    tax_values_present = (
        x[["subtotal", "tax_rate", "tax_amount"]].notna().all(axis=1)
        if tax_fields_present else pd.Series(False, index=x.index)
    )
    defaults = {
        "invoice_no": "", "party_id": "", "party_name": "",
        "issue_date": pd.NaT, "due_date": pd.NaT, "terms_days": None, "currency": "PKR",
        "subtotal": 0.0, "tax_rate": 0.0, "tax_amount": 0.0,
        "total": 0.0, "amount_paid_before_period": 0.0,
    }
    for col, default in defaults.items():
        if col not in x:
            x[col] = default

    for col in ["invoice_no", "party_id", "party_name", "currency"]:
        x[col] = _text_series(x, col, defaults[col])
    x["currency"] = x["currency"].str.upper().replace("", "PKR")
    for col in ["subtotal", "tax_rate", "tax_amount", "total", "amount_paid_before_period"]:
        x[col] = _decimal_series(x, col)
    x["issue_date"] = pd.to_datetime(x["issue_date"], errors="coerce", format="%Y-%m-%d")
    x["due_date"] = pd.to_datetime(x["due_date"], errors="coerce", format="%Y-%m-%d")
    x["terms_days"] = pd.to_numeric(x["terms_days"], errors="coerce")
    due_missing = x["due_date"].isna() & x["issue_date"].notna() & x["terms_days"].notna()
    x.loc[due_missing, "due_date"] = x.loc[due_missing, "issue_date"] + pd.to_timedelta(x.loc[due_missing, "terms_days"], unit="D")
    x["direction"] = direction

    # A missing due date is not silently considered valid; the import layer may
    # provide a default, but the agent flags any still-missing date for review.
    x["balance_due"] = (x["total"] - x["amount_paid_before_period"]).clip(lower=Decimal("0.00"))
    calculated_tax = x["subtotal"] * x["tax_rate"]
    arithmetic_valid = (calculated_tax - x["tax_amount"]).abs() <= Decimal("1.01")
    allowed_rate = (
        ((x["currency"] == "PKR") & x["tax_rate"].isin([Decimal("0.00"), Decimal("0.18")])) |
        ((x["currency"] == "USD") & (x["tax_rate"] == Decimal("0.00")))
    )
    x["tax_check"] = arithmetic_valid & allowed_rate & tax_values_present
    return x


def _read_invoice_pdfs(pdf_dir, vendors):
    """Extract a small set of identifiers from PDFs; extraction is best-effort."""
    records = []
    if not pdf_dir:
        return records
    try:
        folder = Path(pdf_dir)
        if not folder.exists():
            return records
    except (TypeError, ValueError):
        return records

    try:
        import pdfplumber
    except ImportError:
        return [{
            "source_file": "PDF extraction unavailable",
            "invoice_no": "—", "vendor_name": "—", "iban": ""
        }]

    vendor_names = []
    if isinstance(vendors, pd.DataFrame) and "name" in vendors:
        vendor_names = [str(v).strip() for v in vendors["name"].dropna().tolist()]

    for pdf_path in sorted(folder.glob("*.pdf")):
        try:
            with pdfplumber.open(pdf_path) as doc:
                raw = "\n".join(page.extract_text() or "" for page in doc.pages)
            invoice_patterns = [
                r"(?:invoice|bill)\s*(?:number|no\.?|#)\s*[:\-]?\s*([A-Z0-9][A-Z0-9\-_/]+)",
                r"\binv[\s\-]?no\.?\s*[:\-]?\s*([A-Z0-9][A-Z0-9\-_/]+)",
            ]
            iban_match = re.search(r"\bIBAN\s*[:\-]?\s*([A-Z]{2}[0-9A-Z]{10,32})", raw, re.I)
            invoice_no = ""
            for pattern in invoice_patterns:
                match = re.search(pattern, raw, re.I)
                if match:
                    invoice_no = match.group(1).strip(" .,:;")
                    break
            vendor_name = next(
                (name for name in vendor_names if name.lower() in raw.lower()),
                "Unknown"
            )
            records.append({
                "source_file": pdf_path.name,
                "invoice_no": invoice_no or pdf_path.stem,
                "vendor_name": vendor_name,
                "iban": iban_match.group(1).replace(" ", "").upper() if iban_match else ""
            })
        except Exception as exc:
            records.append({
                "source_file": pdf_path.name,
                "invoice_no": pdf_path.stem,
                "vendor_name": "Unknown",
                "iban": "",
                "extraction_note": str(exc)[:180]
            })
    return records


def _normalise_bank(df, fallback_currency):
    x = df.copy() if isinstance(df, pd.DataFrame) else pd.DataFrame()
    for col, default in {
        "line_id": "", "date": pd.NaT, "description": "",
        "reference": "", "debit": 0.0, "credit": 0.0,
        "balance": None, "currency": fallback_currency
    }.items():
        if col not in x:
            x[col] = default
    x["line_id"] = _text_series(x, "line_id")
    x["description"] = _text_series(x, "description")
    x["reference"] = _text_series(x, "reference")
    x["currency"] = _text_series(x, "currency", fallback_currency).str.upper().replace("", fallback_currency)
    x["date"] = pd.to_datetime(x["date"], errors="coerce", format="%Y-%m-%d")
    for col in ["debit", "credit"]:
        x[col] = _decimal_series(x, col)
    # Preserve missing balances as missing: they must not be shown as verified cash.
    if "balance" in x:
        x["balance"] = _decimal_series(x, "balance", default=None)
    else:
        x["balance"] = None
    x["signed_amount"] = x["credit"] - x["debit"]
    return x


def _vendor_master(data):
    vendors = _safe_frame(data, "vendors", ["party_id", "name", "iban", "approval_limit_pkr"])
    for col, default in {"party_id": "", "name": "", "iban": "", "approval_limit_pkr": 500000}.items():
        if col not in vendors:
            vendors[col] = default
    vendors["party_id"] = _text_series(vendors, "party_id")
    vendors["name"] = _text_series(vendors, "name")
    vendors["iban"] = _text_series(vendors, "iban").str.replace(" ", "", regex=False).str.upper()
    vendors["approval_limit_pkr"] = _decimal_series(vendors, "approval_limit_pkr", Decimal("500000.00"))
    return vendors



def _get_groq_key():
    """Read the Groq key from the environment or Streamlit secrets; never log it."""
    import os
    key = os.getenv("GROQ_API_KEY", "").strip()
    if key:
        return key
    try:
        import streamlit as st
        return str(st.secrets.get("GROQ_API_KEY", "")).strip()
    except Exception:
        return ""


def _get_groq_model():
    """Read the Groq model from environment or Streamlit secrets."""
    import os

    model = os.getenv("GROQ_MODEL", "").strip()

    if not model:
        try:
            import streamlit as st
            model = str(st.secrets.get("GROQ_MODEL", "")).strip()
        except Exception:
            model = ""

    return model or "openai/gpt-oss-120b"



def _groq_json(prompt, temperature=0.0, timeout=12):
    """Optional Groq JSON call with caching, retries and safe diagnostics."""
    import os
    import json
    import hashlib
    import time
    import urllib.request
    import urllib.error

    cache_path = DATA / "ai_response_cache.json"
    prompt_key = hashlib.sha256(str(prompt).encode("utf-8")).hexdigest()

    try:
        cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
    except Exception:
        cache = {}

    if _AI_CACHE_ONLY:
        result = cache.get(prompt_key)
        event = {
            "agent": "Groq LLM",
            "message": "Used cached AI result." if result is not None
            else "Cached AI result unavailable; deterministic fallback used."
        }
        _LLM_EVENTS.append(event)
        if callable(_PROGRESS_CALLBACK):
            try:
                _PROGRESS_CALLBACK(event)
            except Exception:
                pass
        return result

    key = _get_groq_key()

    def log_failure(message):
        event = {
            "agent": "Groq LLM",
            "message": f"{message}; deterministic/cached fallback used."
        }
        _LLM_EVENTS.append(event)
        if callable(_PROGRESS_CALLBACK):
            try:
                _PROGRESS_CALLBACK(event)
            except Exception:
                pass
        return cache.get(prompt_key)

    if not key:
        return log_failure("Groq key unavailable")

    payload = {
        "model": _get_groq_model(),
        "temperature": temperature,
        "response_format": {"type": "json_object"},
        "messages": [
            {
                "role": "system",
                "content": "Return valid JSON only. Never invent financial facts."
            },
            {"role": "user", "content": prompt}
        ]
    }

    request = urllib.request.Request(
        "https://api.groq.com/openai/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "FinanceFlow/1.0"
        },
        method="POST"
    )

    # Initial attempt + maximum 2 retries for HTTP 429.
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = json.loads(response.read().decode("utf-8"))

            content = body["choices"][0]["message"]["content"]
            result = json.loads(content)

            if not isinstance(result, dict):
                raise ValueError("Groq returned invalid JSON structure")

            cache[prompt_key] = result

            try:
                cache_path.write_text(
                    json.dumps(cache, indent=2, default=str),
                    encoding="utf-8"
                )
            except Exception:
                pass

            event = {
                "agent": "Groq LLM",
                "message": (
                    "Groq returned a validated JSON response; "
                    "financial calculations remained code-based."
                )
            }
            _LLM_EVENTS.append(event)

            if callable(_PROGRESS_CALLBACK):
                try:
                    _PROGRESS_CALLBACK(event)
                except Exception:
                    pass

            return result

        except urllib.error.HTTPError as exc:
            status = exc.code

            if status == 429 and attempt < 2:
                retry_after = exc.headers.get("Retry-After", "")
                try:
                    delay = min(max(float(retry_after), 1), 10)
                except (ValueError, TypeError):
                    delay = 2 ** (attempt + 1)

                time.sleep(delay)
                continue

            return log_failure(f"Groq HTTP {status}")

        except urllib.error.URLError as exc:
            reason = str(exc.reason)[:150]
            return log_failure(f"Groq connection error: {reason}")

        except (ValueError, KeyError, TypeError, IndexError):
            return log_failure("Groq returned an invalid JSON response")

        except Exception as exc:
            return log_failure(
                f"Groq request error: {type(exc).__name__}"
            )

    return log_failure("Groq HTTP 429 after 2 retries")

    # """Optional Groq JSON call with a disk cache and cache-only fallback mode."""
    # import os
    # import json
    # import hashlib
    # cache_path = DATA / "ai_response_cache.json"
    # prompt_key = hashlib.sha256(str(prompt).encode("utf-8")).hexdigest()
    # try:
    #     cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
    # except Exception:
    #     cache = {}
    # if _AI_CACHE_ONLY:
    #     result = cache.get(prompt_key)
    #     event = {"agent": "Groq LLM", "message": "Used cached AI result." if result is not None else
    #              "Cached AI result unavailable; deterministic fallback used."}
    #     _LLM_EVENTS.append(event)
    #     if callable(_PROGRESS_CALLBACK):
    #         try: _PROGRESS_CALLBACK(event)
    #         except Exception: pass
    #     return result

    # key = _get_groq_key()
    # if not key:
    #     event = {"agent": "Groq LLM", "message": "Groq key unavailable; deterministic/cached fallback used."}
    #     _LLM_EVENTS.append(event)
    #     if callable(_PROGRESS_CALLBACK):
    #         try: _PROGRESS_CALLBACK(event)
    #         except Exception: pass
    #     return cache.get(prompt_key)

    # import urllib.request
    # payload = {
    #     "model": "llama-3.3-70b-versatile",
    #     "temperature": temperature,
    #     "response_format": {"type": "json_object"},
    #     "messages": [
    #         {"role": "system", "content": "Return valid JSON only. Never invent financial facts."},
    #         {"role": "user", "content": prompt}
    #     ]
    # }
    # request = urllib.request.Request(
    #     "https://api.groq.com/openai/v1/chat/completions",
    #     data=json.dumps(payload).encode("utf-8"),
    #     headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    #     method="POST"
    # )
    # try:
    #     with urllib.request.urlopen(request, timeout=timeout) as response:
    #         body = json.loads(response.read().decode("utf-8"))
    #     content = body["choices"][0]["message"]["content"]
    #     result = json.loads(content)
    #     cache[prompt_key] = result
    #     try:
    #         cache_path.write_text(json.dumps(cache, indent=2, default=str), encoding="utf-8")
    #     except Exception:
    #         pass
    #     event = {"agent": "Groq LLM", "message": "Groq returned a validated JSON response; financial calculations remained code-based."}
    #     _LLM_EVENTS.append(event)
    #     if callable(_PROGRESS_CALLBACK):
    #         try: _PROGRESS_CALLBACK(event)
    #         except Exception: pass
    #     return result
    # except Exception:
    #     event = {"agent": "Groq LLM", "message": "Groq request failed; deterministic/cached fallback used."}
    #     _LLM_EVENTS.append(event)
    #     if callable(_PROGRESS_CALLBACK):
    #         try: _PROGRESS_CALLBACK(event)
    #         except Exception: pass
    #     return cache.get(prompt_key)


def _extract_pdf_details(pdf_dir, vendors):
    """Extract invoice fields from PDFs; cache parsed/LLM results for repeatable demos."""
    import json
    cache_path = DATA / "pdf_extraction_cache.json"
    cache = {}
    try:
        cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
    except Exception:
        cache = {}
    records = []
    if not pdf_dir:
        return records
    try:
        import pdfplumber
    except ImportError:
        return records

    vendor_names = []
    if isinstance(vendors, pd.DataFrame) and "name" in vendors:
        vendor_names = [str(v).strip() for v in vendors["name"].dropna().tolist()]

    for path in sorted(Path(pdf_dir).glob("*.pdf")):
        try:
            stat_key = f"{path.name}:{path.stat().st_mtime_ns}:{path.stat().st_size}"
            if stat_key in cache:
                record = dict(cache[stat_key])
                record["subtotal"] = _decimal_value(record.get("subtotal")) if record.get("subtotal") is not None else None
                record["tax"] = _decimal_value(record.get("tax")) if record.get("tax") is not None else None
                record["total"] = _decimal_value(record.get("total")) if record.get("total") is not None else None
                record["line_items"] = [
                    {**item, "quantity": _decimal_value(item.get("quantity")),
                     "unit_price": _decimal_value(item.get("unit_price")),
                     "amount": _decimal_value(item.get("amount"))}
                    for item in record.get("line_items", []) if isinstance(item, dict)
                ]
                record["source_file"] = path.name
                records.append(record)
                continue
            with pdfplumber.open(path) as pdf:
                raw = "\n".join(page.extract_text() or "" for page in pdf.pages)
            invoice_match = re.search(r"Invoice\s*No:\s*([A-Z0-9-]+)", raw, re.I)
            date_match = re.search(r"Invoice\s*Date:\s*(\d{4}-\d{2}-\d{2})", raw, re.I)
            due_match = re.search(r"Due\s*Date:\s*(\d{4}-\d{2}-\d{2})", raw, re.I)
            terms_match = re.search(r"Payment\s*Terms:\s*Net\s+(\d+)", raw, re.I)
            currency_match = re.search(r"Currency:\s*(PKR|USD)", raw, re.I)
            if not due_match and date_match and terms_match:
                computed_due = date.fromisoformat(date_match.group(1)) + timedelta(days=int(terms_match.group(1)))
                due_match = re.match(r"(.*)", computed_due.isoformat())
            subtotal_match = re.search(r"Subtotal\s+(?:PKR|USD)\s+([\d,]+\.\d{2})", raw, re.I)
            tax_match = re.search(r"Sales tax(?:\s*\([^)]*\))?\s+(?:PKR|USD)\s+([\d,]+\.\d{2})", raw, re.I)
            total_match = re.search(r"TOTAL DUE\s+(?:PKR|USD)\s+([\d,]+\.\d{2})", raw, re.I)
            iban_match = re.search(r"\bIBAN:\s*([A-Z0-9]+)", raw, re.I)
            invoice_no = invoice_match.group(1) if invoice_match else path.stem
            vendor_name = next((n for n in vendor_names if n.lower() in raw.lower()), "Unknown")
            parsed_items = []
            for item_line in raw.splitlines():
                item_match = re.match(r"^(.+?)\s+(\d+(?:\.\d+)?)\s+([\d,]+\.\d{2})\s+([\d,]+\.\d{2})$", item_line.strip())
                if item_match:
                    parsed_items.append({
                        "description": item_match.group(1).strip(),
                        "quantity": Decimal(item_match.group(2)),
                        "unit_price": _decimal_value(item_match.group(3)),
                        "amount": _decimal_value(item_match.group(4))
                    })
            parsed = {
                "invoice_no": invoice_no,
                "vendor": vendor_name,
                "issue_date": date_match.group(1) if date_match else None,
                "due_date": due_match.group(1) if due_match else None,
                "terms_days": int(terms_match.group(1)) if terms_match else None,
                "currency": currency_match.group(1).upper() if currency_match else "PKR",
                "subtotal": _decimal_value(subtotal_match.group(1)) if subtotal_match else None,
                "tax": _decimal_value(tax_match.group(1)) if tax_match else None,
                "total": _decimal_value(total_match.group(1)) if total_match else None,
                "iban": iban_match.group(1).upper() if iban_match else "",
                "raw_text": raw[:12000],
                "line_items": parsed_items
            }
            # LLM may structure line items; the deterministic PDF values remain authoritative.
            extraction_prompt = (
                "Extract this invoice into strict JSON with keys invoice_no, vendor, issue_date, terms, "
                "due_date, currency, line_items (array of objects with description, quantity, unit_price, amount), "
                "subtotal, tax, total, IBAN. Use null for missing values. Do not calculate or alter amounts. "
                "Document:\\n" + raw[:12000]
            )
            llm = _groq_json(extraction_prompt)
            required_schema = {"invoice_no", "vendor", "issue_date", "terms", "due_date",
                               "currency", "line_items", "subtotal", "tax", "total", "IBAN"}
            valid_schema = isinstance(llm, dict) and required_schema.issubset(llm.keys()) and isinstance(llm.get("line_items"), list)
            if not valid_schema:
                llm = _groq_json(extraction_prompt + "\\nReturn every required key, using null or [] when unavailable.")
                valid_schema = isinstance(llm, dict) and required_schema.issubset(llm.keys()) and isinstance(llm.get("line_items"), list)
            if valid_schema:
                llm_items = llm.get("line_items")
                item_schema_ok = all(
                    isinstance(item, dict) and {"description", "quantity", "unit_price", "amount"}.issubset(item.keys())
                    for item in llm_items
                )
                if llm_items and item_schema_ok:
                    parsed["line_items"] = llm_items
                parsed["llm_extracted"] = True
            else:
                parsed["llm_extracted"] = False
            parsed["source_file"] = path.name
            parsed["text"] = raw[:12000]
            cache[stat_key] = {k: v for k, v in parsed.items() if k not in ["source_file", "text", "raw_text"]}
            records.append(parsed)
        except Exception as exc:
            records.append({
                "source_file": path.name, "invoice_no": path.stem,
                "vendor": "Unknown", "iban": "", "extraction_error": str(exc)[:180]
            })
    try:
        cache_path.write_text(json.dumps(cache, indent=2, default=str), encoding="utf-8")
    except Exception:
        pass
    return records


def _rate_for_date(fx, when):
    if not isinstance(fx, pd.DataFrame) or fx.empty or pd.isna(when):
        return None
    rates = fx.copy()
    rates["date"] = pd.to_datetime(rates["date"], errors="coerce", format="%Y-%m-%d")
    rates["rate"] = _decimal_series(rates, "rate")
    rates = rates[
        (rates.from_currency.astype(str).str.upper() == "USD") &
        (rates.to_currency.astype(str).str.upper() == "PKR") &
        (rates.date <= pd.Timestamp(when))
    ].sort_values("date")
    return rates.iloc[-1].rate if len(rates) else None


def _subsets_for_amount(candidates, amount, tolerance, max_items=5):
    """Find unique same-party subsets; return an unambiguous list only."""
    import itertools
    matches = []
    rows = [row for _, row in candidates.iterrows()]
    for size in range(2, min(max_items, len(rows)) + 1):
        for combo in itertools.combinations(rows, size):
            total = _decimal_sum(x.balance_due for x in combo)
            if abs(total - amount) <= tolerance:
                matches.append(list(combo))
                if len(matches) > 1:
                    return None
    return matches[0] if len(matches) == 1 else None


def run_financeflow(data, progress_callback=None):
    """
    Four-agent FinanceFlow orchestration.
    All financial calculations are deterministic; Groq is optional and only
    assists with unresolved suggestions and human-readable explanations.
    """
    if not isinstance(data, dict):
        raise TypeError("FinanceFlow expects a dictionary of normalized datasets.")

    global _AI_CACHE_ONLY, _LLM_EVENTS, _PROGRESS_CALLBACK
    _AI_CACHE_ONLY = bool(data.get("use_cached_ai_results", False))
    _LLM_EVENTS = []
    _PROGRESS_CALLBACK = progress_callback
    audit, activity = [], []
    vendors = _vendor_master(data)
    customers = _safe_frame(data, "customers", ["party_id", "name"])
    ap = _normalise_invoices(_safe_frame(data, "ap", []), "payable", vendors)
    ar = _normalise_invoices(_safe_frame(data, "ar", []), "receivable", vendors)
    allinv = pd.concat([ap, ar], ignore_index=True)
    allinv["amount_paid"] = allinv["amount_paid_before_period"].copy()
    allinv["balance_due"] = (allinv["total"] - allinv["amount_paid"]).clip(lower=Decimal("0.00"))
    allinv["fx_gain_loss_pkr"] = Decimal("0.00")
    allinv["fx_booking_rate"] = None
    allinv["fx_settlement_rate"] = None
    fx = _safe_frame(data, "fx", ["date", "from_currency", "to_currency", "rate"])

    # 1. Invoice Agent: CSV validation + structured PDF extraction and validation.
    pdf_records = _extract_pdf_details(data.get("pdf_dir"), vendors)
    inv_checks = []
    seen_invoice_keys = set()
    vendor_ids = set(vendors.party_id.astype(str))
    customer_ids = set(customers.party_id.astype(str)) if isinstance(customers, pd.DataFrame) and "party_id" in customers else set()
    for _, row in allinv.iterrows():
        checks = []
        if not bool(row.tax_check):
            checks.append("tax_math_or_allowed_rate_mismatch")
        if pd.isna(row.issue_date) or pd.isna(row.due_date) or row.due_date < row.issue_date:
            checks.append("date_validation")
        if not row.invoice_no:
            checks.append("missing_invoice_number")
        if not row.party_name:
            checks.append("missing_party_name")
        duplicate_key = (row.direction, row.currency, row.party_id, row.invoice_no.casefold())
        if row.invoice_no and duplicate_key in seen_invoice_keys:
            checks.append("duplicate_invoice_number")
        if row.invoice_no:
            seen_invoice_keys.add(duplicate_key)
        if row.direction == "payable" and (not row.party_id or row.party_id not in vendor_ids):
            checks.append("unknown_vendor")
        if row.direction == "receivable" and customer_ids and row.party_id not in customer_ids:
            checks.append("unknown_customer")
        evidence = [
            bool(row.tax_check), pd.notna(row.issue_date), pd.notna(row.due_date),
            bool(str(row.invoice_no).strip()), bool(str(row.party_name).strip()),
            row.party_id in (vendor_ids if row.direction == "payable" else customer_ids)
        ]
        validation_confidence = sum(evidence) / len(evidence)
        inv_checks.append({
            "invoice_no": row.invoice_no, "party_name": row.party_name,
            "direction": row.direction, "currency": row.currency,
            "total": row.total, "tax_valid": bool(row.tax_check),
            "checks": ", ".join(checks) or "all checks passed",
            "confidence": validation_confidence,
            "status": "approved_for_posting" if not checks and validation_confidence >= .85 else "needs_review"
        })

    for _, checked in allinv.iterrows():
        evidence = [
            bool(checked.tax_check), pd.notna(checked.issue_date), pd.notna(checked.due_date),
            bool(str(checked.invoice_no).strip()), bool(str(checked.party_name).strip()),
            checked.party_id in (vendor_ids if checked.direction == "payable" else customer_ids)
        ]
        validation_confidence = sum(evidence) / len(evidence)
        _log(audit, activity, "Invoice Agent", "validate_invoice", checked.invoice_no,
             "CSV invoice validation", validation_confidence,
             f"{checked.invoice_no}: {'tax valid' if bool(checked.tax_check) else 'tax mismatch or tax data missing'}.")

    pdf_validation = []
    vendor_name_set = set(vendors.name.astype(str).str.casefold())
    for pdf in pdf_records:
        checks = []
        subtotal, tax, total = pdf.get("subtotal"), pdf.get("tax"), pdf.get("total")
        currency = pdf.get("currency", "PKR")
        expected_tax = (_decimal_value(subtotal) * (Decimal("0.18") if currency == "PKR" else Decimal("0.00")))
        line_items = pdf.get("line_items", [])
        if not line_items:
            checks.append("line_items_missing")
        if line_items and subtotal is not None:
            try:
                item_sum = _decimal_sum(_decimal_value(item.get("amount")) for item in line_items if isinstance(item, dict))
                if abs(item_sum - _decimal_value(subtotal)) > Decimal("1.00"):
                    checks.append("line_items_subtotal_mismatch")
            except Exception:
                checks.append("line_item_schema_invalid")
        if subtotal is None or tax is None or total is None:
            checks.append("missing_required_amount")
        else:
            if abs(_decimal_value(subtotal) + _decimal_value(tax) - _decimal_value(total)) > Decimal("1.00"):
                checks.append("subtotal_plus_tax_mismatch")
            if abs(_decimal_value(tax) - expected_tax) > Decimal("1.00"):
                checks.append("tax_rate_mismatch")
        issue_date = pd.to_datetime(pdf.get("issue_date"), errors="coerce", format="%Y-%m-%d")
        due_date = pd.to_datetime(pdf.get("due_date"), errors="coerce", format="%Y-%m-%d")
        if pd.isna(issue_date) or pd.isna(due_date) or due_date < issue_date:
            checks.append("date_validation")
        if str(pdf.get("vendor", "Unknown")).casefold() not in vendor_name_set:
            checks.append("unknown_vendor")
        duplicate_pdf = allinv[
            (allinv.invoice_no.astype(str).str.casefold() == str(pdf.get("invoice_no", "")).casefold()) &
            (allinv.party_name.astype(str).str.casefold() == str(pdf.get("vendor", "")).casefold())
        ]
        if len(duplicate_pdf):
            checks.append("duplicate_invoice_number")
        pdf_confidence = max(.50, 1.0 - .10 * len(checks))
        pdf_validation.append({
            "invoice_no": pdf.get("invoice_no"), "party_name": pdf.get("vendor"),
            "source_file": pdf.get("source_file"), "issue_date": pdf.get("issue_date"),
            "terms_days": pdf.get("terms_days"), "due_date": pdf.get("due_date"),
            "currency": currency, "subtotal": subtotal, "tax": tax, "total": total,
            "iban": pdf.get("iban", ""), "line_items": pdf.get("line_items", []),
            "checks": ", ".join(checks) or "all checks passed",
            "confidence": pdf_confidence,
            "status": "needs_review" if checks or pdf_confidence < .85 else "approved_for_posting"
        })
    invoice_checks = pd.DataFrame(inv_checks + pdf_validation)
    # 2. Reconciliation Agent.
    bank_pkr = _normalise_bank(_safe_frame(data, "bank_pkr", []), "PKR")
    bank_usd = _normalise_bank(_safe_frame(data, "bank_usd", []), "USD")
    bank = pd.concat([bank_pkr, bank_usd], ignore_index=True)
    reconciliation_rows = []
    ledger_postings = []
    fx_postings = []
    applied = set()

    for _, br in bank.iterrows():
        amount = abs(br.signed_amount)
        direction = "receivable" if br.signed_amount > 0 else "payable"
        candidates = allinv[
            (allinv.currency == br.currency) &
            (allinv.direction == direction) &
            (allinv.balance_due > Decimal("0.005"))
        ].copy()
        reference = str(br.reference or "").strip()
        description = str(br.description or "")
        text = (reference + " " + description).casefold()
        tolerance = Decimal("500.00") if br.currency == "PKR" else Decimal("1.00")
        selected = []
        rule, confidence, reason, status = "unmatched", 0.0, "No invoice matched; ledger classification proposed.", "unmatched"
        ledger_account = ""

        # Bank fees deducted from a customer receipt: clear the full invoice and post the shortfall.
        if not selected and direction == "receivable" and reference and reference.lower() != "nan":
            for _, inv in candidates.iterrows():
                diff = inv.balance_due - amount
                if str(inv.invoice_no).casefold() in text and 0 < diff <= tolerance:
                    selected = [inv]
                    rule, confidence = "bank_charges_deducted", .97
                    ledger_account = "Bank Charges"
                    reason = f"Invoice settled net of {br.currency} {diff:,.2f} bank charges."
                    ledger_postings.append({"line_id": br.line_id, "account": "Bank Charges",
                                            "currency": br.currency, "amount": round(diff, 2),
                                            "reason": "Bank fee deducted from customer receipt"})
                    break

        # 1. Invoice number embedded in noisy reference or narration.
        if not selected and reference and reference.lower() != "nan":
            for _, inv in candidates.iterrows():
                if str(inv.invoice_no).casefold() in text and abs(inv.balance_due - amount) <= max(tolerance, amount * Decimal("0.005")):
                    selected = [inv]
                    rule, confidence = "invoice_number_contains", .99
                    reason = "Invoice number found inside the bank reference/narration."
                    break

        # 2. One bank line paying 2–5 invoices for one party (unique subset only).
        if not selected and direction == "receivable":
            party_words = [w for w in re.sub(r"[^a-z0-9 ]", " ", description.casefold()).split() if len(w) > 3]
            party_candidates = candidates[
                candidates.party_name.astype(str).str.casefold().apply(
                    lambda n: any(w in n for w in party_words) if party_words else False
                )
            ]
            if len(party_candidates) >= 2:
                subset = _subsets_for_amount(party_candidates, amount, tolerance, 5)
                if subset:
                    selected = subset
                    rule, confidence = "one_to_many_subset_sum", .97
                    reason = f"One transfer uniquely covers {len(selected)} open invoices for the same customer."

        # 3. Partial invoice payment, same party and invoice number.
        if not selected and reference and reference.lower() != "nan":
            for _, inv in candidates.iterrows():
                expected_wht_net = inv.balance_due - inv.subtotal * Decimal("0.04")
                is_wht_net = abs(expected_wht_net - amount) <= tolerance
                if str(inv.invoice_no).casefold() in text and amount < inv.balance_due - tolerance and not is_wht_net:
                    selected = [inv]
                    rule, confidence = "partial_payment", .98
                    reason = "Bank amount is a partial settlement of the referenced invoice."
                    break

        # 4. Overpayment: settle invoice and leave excess in customer credit.
        if not selected and direction == "receivable" and reference and reference.lower() != "nan":
            for _, inv in candidates.iterrows():
                if str(inv.invoice_no).casefold() in text and amount > inv.balance_due + tolerance:
                    selected = [inv]
                    rule, confidence = "overpayment", .98
                    ledger_account = "Customer Credit"
                    reason = "Invoice settled; excess amount is posted to Customer Credit."
                    break

        # 5. Withholding tax: net bank receipt equals gross invoice less 4% subtotal.
        if not selected and direction == "receivable" and reference and reference.lower() != "nan":
            for _, inv in candidates.iterrows():
                net = inv.balance_due - inv.subtotal * Decimal("0.04")
                if str(inv.invoice_no).casefold() in text and abs(net - amount) <= tolerance:
                    selected = [inv]
                    rule, confidence = "withholding_tax", .98
                    ledger_account = "Withholding Tax Receivable"
                    reason = "Net receipt reconciles after 4% withholding; difference goes to Withholding Tax Receivable."
                    break

        # 6. Exact amount plus party narration.
        if not selected and len(candidates):
            desc = re.sub(r"[^a-z0-9 ]", " ", description.casefold())
            ranked = []
            for _, inv in candidates.iterrows():
                party = str(inv.party_name).casefold()
                tokens = [w for w in party.split() if len(w) > 3]
                if party and (party in desc or any(w in desc for w in tokens)):
                    diff = abs(inv.balance_due - amount)
                    if diff <= tolerance:
                        ranked.append((diff, inv))
            if ranked:
                ranked.sort(key=lambda x: x[0])
                selected = [ranked[0][1]]
                rule, confidence = "party_and_amount", .93
                reason = "Party narration and amount agree with an open invoice."

        # 7. Unique amount match.
        if not selected and len(candidates):
            near = candidates[candidates.balance_due.apply(lambda value: abs(value - amount) <= tolerance)]
            if len(near) == 1:
                selected = [near.iloc[0]]
                rule, confidence = "unique_amount", .82
                reason = "Only one open invoice is within the currency tolerance."

        # 8. Optional LLM for leftovers only. Confidence is capped and never auto-posted.
        if not selected and len(candidates):
            candidate_view = candidates[["invoice_no", "party_name", "currency", "balance_due"]].to_dict("records")
            suggestion = _groq_json(
                "Suggest invoice links for this unmatched bank line. Return JSON with invoice_nos (array), "
                "reason (string), confidence (number). Do not invent invoice numbers. "
                f"Bank line: {br.to_dict()}. Candidate invoices: {candidate_view}"
            )
            if isinstance(suggestion, dict):
                proposed_raw = suggestion.get("invoice_nos", [])
                proposed = [str(x).strip() for x in proposed_raw] if isinstance(proposed_raw, list) else []
                valid = candidates[candidates.invoice_no.astype(str).isin(proposed)]
                try:
                    proposed_confidence = float(suggestion.get("confidence", 0))
                except (TypeError, ValueError):
                    proposed_confidence = 0.0
                if (proposed and len(valid) == len(proposed) and
                        0.0 <= proposed_confidence <= 1.0 and
                        isinstance(suggestion.get("reason", ""), str)):
                    selected = [row for _, row in valid.iterrows()]
                    rule = "llm_leftover_suggestion"
                    confidence = min(proposed_confidence, .70)
                    status = "suggested"
                    reason = suggestion.get("reason", "LLM suggested a possible link.")[:500]

        linked = []
        if selected:
            total_open = _decimal_sum(inv.balance_due for inv in selected)
            remaining_payment = amount
            applied_invoice_amounts = []
            for inv in selected:
                key = (inv.direction, inv.currency, inv.party_id, inv.invoice_no)
                if key in applied and rule != "partial_payment":
                    continue
                open_amt = inv.balance_due
                paid = min(open_amt, remaining_payment)
                if rule in ["withholding_tax", "bank_charges_deducted"]:
                    paid = open_amt
                    # The shortfall is separately posted to a tax receivable or bank charges account.
                    if rule == "withholding_tax":
                        ledger_postings.append({"line_id": br.line_id, "account": "Withholding Tax Receivable",
                                                "currency": br.currency, "amount": round(open_amt - amount, 2),
                                                "reason": "4% withholding tax deducted"})
                else:
                    paid = min(open_amt, remaining_payment)
                idxs = allinv.index[
                    (allinv.direction == inv.direction) &
                    (allinv.currency == inv.currency) &
                    (allinv.invoice_no == inv.invoice_no)
                ].tolist()
                if idxs:
                    idx = idxs[0]
                    allinv.at[idx, "amount_paid"] = allinv.at[idx, "amount_paid"] + paid
                    allinv.at[idx, "balance_due"] = max(Decimal("0.00"), allinv.at[idx, "total"] - allinv.at[idx, "amount_paid"])
                remaining_payment -= paid
                applied.add(key)
                linked.append(str(inv.invoice_no))
                applied_invoice_amounts.append(paid)
                if br.currency == "USD":
                    booking = _rate_for_date(fx, inv.issue_date)
                    settlement = _rate_for_date(fx, br.date)
                    if booking is not None and settlement is not None:
                        gain = (settlement - booking) * paid
                        if direction == "payable":
                            gain = -gain
                        gain = gain.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
                        allinv.loc[allinv.invoice_no == inv.invoice_no, "fx_gain_loss_pkr"] += gain
                        allinv.loc[allinv.invoice_no == inv.invoice_no, "fx_booking_rate"] = booking
                        allinv.loc[allinv.invoice_no == inv.invoice_no, "fx_settlement_rate"] = settlement
                        fx_account = "FX Gain" if gain >= 0 else "FX Loss"
                        ledger_account = fx_account
                        ledger_postings.append({"line_id": br.line_id, "account": fx_account,
                                                "currency": "PKR", "amount": abs(gain),
                                                "reason": f"Realised FX {'gain' if gain >= 0 else 'loss'} on USD settlement"})
                        fx_postings.append({"line_id": br.line_id, "invoice_no": inv.invoice_no,
                                            "direction": direction, "usd_amount": paid, "booking_rate": booking,
                                            "settlement_rate": settlement, "realised_fx_gain_loss_pkr": round(gain, 2)})
                if remaining_payment <= 0:
                    break
            excess = max(Decimal("0.00"), amount - _decimal_sum(applied_invoice_amounts))
            if excess > tolerance and rule == "overpayment":
                ledger_postings.append({"line_id": br.line_id, "account": "Customer Credit",
                                        "currency": br.currency, "amount": round(excess, 2),
                                        "reason": "Customer paid more than invoice balance"})
            if rule == "partial_payment":
                status = "partially_matched"
            elif rule == "llm_leftover_suggestion":
                status = "suggested"
            elif status != "suggested":
                status = "matched"
            if rule not in ["partial_payment", "withholding_tax", "overpayment"]:
                status = "matched" if status != "suggested" else status
        else:
            # Ledger classification for non-invoice bank activity.
            desc = description.casefold()
            if "rent" in desc:
                ledger_account = "Rent Expense"
            elif "profit" in desc or "interest" in desc:
                ledger_account = "Bank Profit Income"
            elif "fee" in desc or "charge" in desc or "maintenance" in desc:
                ledger_account = "Bank Charges"
            else:
                ledger_account = "Suspense - Review Required"
            ledger_postings.append({"line_id": br.line_id, "account": ledger_account,
                                    "currency": br.currency, "amount": amount,
                                    "reason": "Unmatched bank activity; proposed posting only."})

        if selected and rule != "llm_leftover_suggestion":
            selected_value = _decimal_sum(x.balance_due for x in selected)
            fit = Decimal("1.0") - min(Decimal("1.0"), abs(selected_value - amount) / max(selected_value, amount, Decimal("1.00")))
            evidence = Decimal("0.70") if rule in ["invoice_number_contains", "partial_payment", "overpayment",
                                                   "withholding_tax", "bank_charges_deducted"] else Decimal("0.60")
            confidence = min(0.99, float(evidence + Decimal("0.29") * fit))
        if selected:
            gross_selected = _decimal_sum(inv.balance_due for inv in selected)
            difference = Decimal("0.00") if rule == "partial_payment" else amount - gross_selected
        else:
            difference = br.signed_amount
        answer_key_rule = {
            "invoice_number_contains": "exact",
            "party_and_amount": "amount_party",
            "unique_amount": "tolerance",
            "bank_charges_deducted": "tolerance",
            "one_to_many_subset_sum": "one_to_many",
            "partial_payment": "partial",
            "overpayment": "exact_with_overpayment",
            "withholding_tax": "llm_reasoning",
            "llm_leftover_suggestion": "llm_reasoning",
            "unmatched": "none",
        }.get(rule, rule)
        posting_destination = ledger_account
        if ledger_account == "Bank Profit Income":
            posting_destination = "Bank Profit / Interest Income"
        elif ledger_account == "Customer Credit":
            posting_destination = "Customer Credit (overpayment)"
        reconciliation_rows.append({
            "line_id": br.line_id, "date": br.date, "currency": br.currency,
            "description": description, "reference": br.reference,
            "signed_amount": br.signed_amount,
            "invoice_no": ", ".join(linked), "invoice_nos": linked,
            "rule": rule, "matching_rule": answer_key_rule,
            "difference": round(difference, 2),
            "post_difference_to": posting_destination,
            "confidence": confidence, "match_status": status,
            "reason": reason, "ledger_account": ledger_account
        })
        _log(audit, activity, "Reconciliation Agent", "reconcile_bank_line", br.line_id,
             rule, confidence, f"{br.line_id}: {status} — {reason}")

    reconciliation = pd.DataFrame(reconciliation_rows)

    # 3. Fraud Detection Agent: scoring is deterministic; LLM can only explain.
    alerts = []
    def add_alert(entity, entity_id, title, score, hits, explanation, action, level=None):
        level = level or ("high" if score >= 60 else "medium" if score >= 30 else "low")
        llm_text = _groq_json(
            "Return JSON with explanation and recommended_action. Explain only these verified rule hits; "
            "do not alter their meaning or score. " + str({"entity": entity, "entity_id": entity_id,
            "rules_hit": hits, "explanation": explanation, "recommended_action": action})
        )
        if isinstance(llm_text, dict):
            explanation = str(llm_text.get("explanation", explanation))[:700]
            action = str(llm_text.get("recommended_action", action))[:500]
        alerts.append({
            "entity": entity, "entity_id": str(entity_id), "title": title,
            "risk_score": int(min(score, 100)), "level": level,
            "rules_hit": ", ".join(hits), "explanation": explanation,
            "recommended_action": action
        })
        _log(audit, activity, "Fraud Detection Agent", "flag_for_review", entity_id,
             ", ".join(hits), min(score / 100, 1.0), title)

    # PDFs: duplicate and IBAN change; PDF 03 tax mismatch.
    for pdf in pdf_records:
        hits, score = [], 0
        existing = allinv[allinv.invoice_no.astype(str).str.casefold() == str(pdf.get("invoice_no", "")).casefold()]
        vendor = vendors[vendors.name.astype(str).str.casefold() == str(pdf.get("vendor", "")).casefold()]
        if len(existing):
            score += 40
            hits.append("duplicate_invoice")
        if len(vendor) and pdf.get("iban"):
            master_iban = str(vendor.iloc[0].iban).replace(" ", "").upper()
            if master_iban and str(pdf["iban"]).replace(" ", "").upper() != master_iban:
                score += 40
                hits.append("bank_detail_change")
        validation = next((x for x in pdf_validation if x["invoice_no"] == pdf.get("invoice_no")), {})
        if "tax_rate_mismatch" in validation.get("checks", "") or "subtotal_plus_tax_mismatch" in validation.get("checks", ""):
            score += 15
            hits.append("pdf_tax_mismatch")
        if score:
            add_alert("invoice_pdf", pdf.get("invoice_no"), " · ".join(h.replace("_", " ").title() for h in hits),
                      score, hits, f"{pdf.get('vendor')}: {', '.join(hits)} detected from the source PDF.",
                      "Hold for human review. Verify the source document and vendor bank details independently.")

    # CSV-based fraud rules.
    for _, row in ap.iterrows():
        hits, score = [], 0
        same_no = ap[(ap.party_id == row.party_id) & (ap.invoice_no.str.casefold() == row.invoice_no.casefold())]
        same_amount_other_no = ap[(ap.party_id == row.party_id) & ((ap.total - row.total).abs() < Decimal("0.01")) &
                                  (ap.invoice_no.str.casefold() != row.invoice_no.casefold())]
        if len(same_no) > 1:
            score += 40
            hits.append("same_vendor_same_invoice_number")
        elif len(same_amount_other_no):
            same_vendor_months = ap[(ap.party_id == row.party_id) &
                                    ((ap.total - row.total).abs() < Decimal("0.01"))].issue_date.dt.to_period("M").dropna().unique()
            recurring_monthly = (
                str(row.currency).upper() == "USD" and len(same_vendor_months) >= 2
                and len(same_amount_other_no) >= 1
            )
            if not recurring_monthly:
                score += 15
                hits.append("same_amount_different_invoice_number")

        vendor = vendors[vendors.party_id == row.party_id]
        if not len(vendor):
            score += 30
            hits.append("unknown_vendor")
        if len(vendor):
            vendor_amounts = ap[ap.party_id == row.party_id]["total"]
            median = _decimal_median(vendor_amounts.tolist()) if len(vendor_amounts) else Decimal("0.00")
            if median > 0 and row.total > Decimal("3") * median:
                score += 25
                hits.append("outlier_amount")
        if not bool(row.tax_check):
            score += 15
            hits.append("tax_mismatch")
        if pd.notna(row.issue_date) and (
            row.issue_date > pd.Timestamp(AS_OF_DATE) or
            (pd.Timestamp(AS_OF_DATE) - row.issue_date).days > 180
        ):
            score += 15
            hits.append("date_anomaly")
        if row.total > 0 and row.total % Decimal("10000") == 0 and abs(row.tax_amount) < Decimal("0.01"):
            score += 10
            hits.append("round_number_no_tax")
        if score:
            add_alert("invoice", row.invoice_no, " · ".join(h.replace("_", " ").title() for h in hits),
                      score, hits, f"{row.party_name}: deterministic checks found {', '.join(hits)}.",
                      "Review the invoice, vendor master and supporting documents before approval.")

    # Threshold splitting: group at least two near-limit bills per vendor/month.
    ap_month = ap.copy()
    ap_month["month"] = ap_month.issue_date.dt.to_period("M")
    for (vendor_id, month), group in ap_month.groupby(["party_id", "month"], dropna=False):
        vendor = vendors[vendors.party_id == vendor_id]
        if len(vendor):
            limit = vendor.iloc[0].approval_limit_pkr
            near = group[(group.total >= Decimal("0.90") * limit) & (group.total <= limit)]
            if len(near) >= 2:
                for _, row in near.iterrows():
                    if not any(a["entity_id"] == str(row.invoice_no) and "threshold_splitting" in a["rules_hit"] for a in alerts):
                        add_alert("invoice", row.invoice_no, "Approval threshold splitting pattern",
                                  25, ["threshold_splitting"], "Two or more same-vendor invoices in one month are each 90–100% of the approval limit.",
                                  "Review whether the invoices represent separate legitimate purchases or split approvals.", "medium")

    # Weekend payment detection (Sunday only per brief).
    for _, br in bank.iterrows():
        if pd.notna(br.date) and br.date.weekday() == 6 and br.signed_amount < 0:
            add_alert("bank_line", br.line_id, "Sunday vendor payment", 10,
                      ["sunday_payment"], f"{br.line_id} is a vendor debit dated Sunday {br.date.date()}.",
                      "Verify the payment authorization and bank posting date.")

    # Overpayment alerts are based on the deterministic reconciliation rule.
    for _, rr in reconciliation.iterrows():
        if rr.rule == "overpayment":
            add_alert("bank_line", rr.line_id, "Customer overpayment", 20,
                      ["overpayment"], rr.reason, "Confirm customer credit and leave the excess unapplied.")

    alerts_df = pd.DataFrame(alerts)
    for pdf_row in pdf_validation:
        _log(audit, activity, "Invoice Agent", "validate_pdf_invoice", pdf_row.get("invoice_no"),
             pdf_row.get("checks", "PDF schema validation"),
             float(pdf_row.get("confidence", .50)),
             f"{pdf_row.get('invoice_no')}: {pdf_row.get('status')} — {pdf_row.get('checks')}")

    # 4. Reporting Agent: as-of ageing and due-date forecasts, separately by currency.
    allinv = allinv.copy()
    ar_live = allinv[allinv.direction == "receivable"].copy()
    ap_live = allinv[allinv.direction == "payable"].copy()
    asof = pd.Timestamp(AS_OF_DATE)
    ar_live["days_past_due"] = (asof - ar_live.due_date).dt.days.clip(lower=0).fillna(0)
    ar_live["aging_bucket"] = pd.cut(
        ar_live.days_past_due, [-1, 0, 30, 60, 90, 99999],
        labels=["Current", "1–30 days", "31–60 days", "61–90 days", "90+ days"]
    )
    ar_live["aging_bucket"] = ar_live["aging_bucket"].astype(str)
    ap_live["days_past_due"] = (asof - ap_live.due_date).dt.days.clip(lower=0).fillna(0)
    ap_live.loc[ap_live.balance_due <= Decimal("0.005"), "days_past_due"] = 0
    ap_live["aging_bucket"] = pd.cut(
        ap_live.days_past_due, [-1, 0, 30, 60, 90, 99999],
        labels=["Current", "1-30", "31-60", "61-90", "90+"]
    ).astype(str)
    open_ar = ar_live[ar_live.balance_due > Decimal("0.005")]
    open_ap = ap_live[ap_live.balance_due > Decimal("0.005")]
    aging_rows = []
    for currency in ["PKR", "USD"]:
        for bucket in ["Current", "1–30 days", "31–60 days", "61–90 days", "90+ days"]:
            subset = open_ar[(open_ar.currency == currency) & (open_ar.aging_bucket == bucket)]
            aging_rows.append({"currency": currency, "aging_bucket": bucket,
                               "invoices": len(subset), "balance": _decimal_sum(subset.balance_due.tolist())})
    aging = pd.DataFrame(aging_rows)

    ap_aging_rows = []
    for currency in ["PKR", "USD"]:
        for bucket in ["Current", "1-30", "31-60", "61-90", "90+"]:
            subset = open_ap[(open_ap.currency == currency) & (open_ap.aging_bucket == bucket)]
            ap_aging_rows.append({
                "currency": currency, "aging_bucket": bucket,
                "invoices": len(subset), "balance": _decimal_sum(subset.balance_due.tolist())
            })
    ap_aging = pd.DataFrame(ap_aging_rows)

    cash_flow_rows = []
    for currency, statement in [("PKR", bank_pkr), ("USD", bank_usd)]:
        ordered = statement.sort_values("date")
        known = ordered[ordered.balance.notna()]
        opening_balance = None
        closing_balance = known.iloc[-1].balance if len(known) else None
        if len(known):
            first = known.iloc[0]
            opening_balance = first.balance - first.signed_amount
        inflows = _decimal_sum(statement.credit.tolist())
        outflows = _decimal_sum(statement.debit.tolist())
        net_flow = inflows - outflows
        calculated_close = opening_balance + net_flow if opening_balance is not None else None
        cash_flow_rows.append({
            "currency": currency, "opening_balance": opening_balance,
            "inflows": inflows, "outflows": outflows, "net_cash_flow": net_flow,
            "calculated_closing_balance": calculated_close,
            "bank_closing_balance": closing_balance,
            "reconciles": calculated_close == closing_balance if calculated_close is not None and closing_balance is not None else False
        })
    cash_flow_actuals = pd.DataFrame(cash_flow_rows)

    probabilities = {"Current": .95, "1–30 days": .80, "31–60 days": .60, "61–90 days": .40, "90+ days": .20}
    forecast_rows = []
    cash_opening = {"PKR": None, "USD": None}
    # Cash position at the reporting date is the opening point for each currency forecast.
    def statement_closing(frame):
        known = frame[frame.balance.notna()].sort_values("date")
        return known.iloc[-1].balance if len(known) else None
    cash_opening["PKR"] = statement_closing(bank_pkr)
    cash_opening["USD"] = statement_closing(bank_usd)
    for currency in ["PKR", "USD"]:
        running_cash = cash_opening[currency]
        for week in range(1, 14):
            week_start = asof + pd.Timedelta(days=(week - 1) * 7 + 1)
            week_end = asof + pd.Timedelta(days=week * 7)
            expected_in = Decimal("0.00")
            for _, row in open_ar.iterrows():
                if row.currency != currency or pd.isna(row.due_date):
                    continue
                due_week = max(1, int(max(0, (row.due_date - asof).days - 1) // 7) + 1)
                if due_week == week:
                    expected_in += row.balance_due * Decimal(str(probabilities.get(row.aging_bucket, .20)))
            expected_out = Decimal("0.00")
            for _, row in open_ap.iterrows():
                if row.currency != currency or pd.isna(row.due_date):
                    continue
                due_week = max(1, int(max(0, (row.due_date - asof).days - 1) // 7) + 1)
                if due_week == week:
                    expected_out += row.balance_due
            if running_cash is not None:
                running_cash = running_cash + expected_in - expected_out
            forecast_rows.append({
                "currency": currency, "week": week,
                "horizon": f"Week {week}", "week_start": week_start.date().isoformat(),
                "week_end": week_end.date().isoformat(),
                "expected_inflows": expected_in.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                "expected_outflows": expected_out.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                "projected_cash": running_cash.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if running_cash is not None else None
            })
    forecast = pd.DataFrame(forecast_rows)

    # Closing balances are independently taken from each statement's last reported balance.
    cash_pkr = cash_opening["PKR"]
    cash_usd = cash_opening["USD"]
    fx_demo_rate = _rate_for_date(fx, pd.Timestamp(AS_OF_DATE))
    cash_usd_pkr = cash_usd * fx_demo_rate if cash_usd is not None and fx_demo_rate else None

    allinv["days_past_due"] = (asof - allinv.due_date).dt.days.clip(lower=0).fillna(0)
    allinv.loc[allinv.balance_due <= .005, "days_past_due"] = 0
    allinv["aging_bucket"] = pd.NA
    open_mask = allinv.balance_due > .005
    allinv.loc[open_mask, "aging_bucket"] = pd.cut(
        allinv.loc[open_mask, "days_past_due"],
        [-1, 0, 30, 60, 90, 99999],
        labels=["Current", "1-30", "31-60", "61-90", "90+"]
    ).astype(str)
    allinv["status"] = "open"
    allinv.loc[allinv.balance_due <= .005, "status"] = "paid"
    partial_mask = (allinv.amount_paid > .005) & (allinv.balance_due > .005)
    allinv.loc[partial_mask, "status"] = "partially_paid"
    overdue_mask = (allinv.balance_due > .005) & (allinv.due_date < asof)
    allinv.loc[overdue_mask & partial_mask, "status"] = "partially_paid (overdue)"
    allinv.loc[overdue_mask & ~partial_mask, "status"] = "overdue"

    reminders = []
    for _, row in open_ar[open_ar.days_past_due > 0].sort_values("days_past_due", ascending=False).iterrows():
        late = int(row.days_past_due)
        bucket = str(row.aging_bucket)
        tone = "polite" if bucket in ["1–30 days"] else "firm" if bucket in ["31–60 days"] else "escalation"
        fallback_body = (
            f"Subject: Payment reminder — {row.invoice_no}\n\nDear {row.party_name},\n\n"
            f"Our records show {row.currency} {row.balance_due:,.2f} remains outstanding "
            f"for invoice {row.invoice_no}. The invoice is {late} days past due. "
            "Please confirm the expected payment date.\n\nKind regards,\nFinance Team"
        )
        draft = _groq_json(
            f"Write a concise {tone} payment reminder email as a draft only. Do not claim it was sent. "
            f"Customer={row.party_name}; invoice={row.invoice_no}; balance={row.currency} {row.balance_due}; "
            f"days_past_due={late}. Return JSON with subject and body."
        )
        body = fallback_body
        if isinstance(draft, dict) and draft.get("body"):
            body = f"Subject: {draft.get('subject', 'Payment reminder')}\n\n{draft['body']}"
        reminders.append({"customer": row.party_name, "invoice_no": row.invoice_no,
                          "balance": f"{row.currency} {row.balance_due:,.2f}",
                          "body": body, "tone": tone, "status": "draft_only"})
        _log(audit, activity, "Reporting Agent", "draft_reminder", row.invoice_no,
             f"aging_bucket={bucket}; tone={tone}",
             sum(bool(str(value).strip()) for value in [row.party_name, row.invoice_no, row.currency, row.balance_due]) / 4,
             f"Prepared a {tone} reminder draft for {row.invoice_no}; not sent.")

    reports = {
        "forecast": forecast, "aging": aging, "ap_aging": ap_aging,
        "cash_flow_actuals": cash_flow_actuals, "reminders": reminders,
        "cash_balance": cash_pkr, "cash_balance_status": "reported" if cash_pkr is not None else "unavailable",
        "cash_balance_pkr": cash_pkr, "cash_balance_usd": cash_usd,
        "cash_balance_usd_pkr_equivalent": cash_usd_pkr,
        "fx_demo_rate": fx_demo_rate, "fx_postings": pd.DataFrame(fx_postings),
        "ledger_postings": pd.DataFrame(ledger_postings),
        "invoice_balances": allinv.copy(), "as_of_date": AS_OF_DATE.isoformat()
    }
    for event_no, event in enumerate(_LLM_EVENTS, start=1):
        _log(audit, activity, "Groq LLM", "ai_assist", f"llm-{event_no}",
             "Structured JSON assistance; no money calculations delegated",
             .70, event.get("message", "AI assistance completed."))

    _PROGRESS_CALLBACK = None
    return {
        "invoice_checks": invoice_checks,
        "reconciliation": reconciliation,
        "alerts": alerts_df,
        "reports": reports,
        "audit": audit,
        "agent_actions": pd.DataFrame(audit),
        "activity": activity,
        "review_decisions": {},
        "pdf_extractions": pd.DataFrame(pdf_validation)
    }
