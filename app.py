"""Groceries Splitter: photograph receipts, let Claude read + categorize items,
correct its guesses, and get the Venmo amount."""

import base64
import hmac
import io
import json
import os
import re
from pathlib import Path

import anthropic
import pandas as pd
import streamlit as st
from dotenv import load_dotenv
from pillow_heif import register_heif_opener
from PIL import Image, ImageOps

register_heif_opener()  # lets Pillow open iPhone HEIC photos
load_dotenv()  # reads ANTHROPIC_API_KEY from .env locally
DEFAULT_RULES = Path(__file__).parent / "default_rules.md"
MODEL = "claude-sonnet-5-5"
SHARED = "shared"
PERSON_A = "Angela"  # owes money
PERSON_B = "Jason"  # pays at the store, gets Venmo'd
CATEGORIES = [SHARED, PERSON_B, PERSON_A]

st.set_page_config(page_title="Groceries Splitter", page_icon="🧾", layout="wide")


def secret(name: str) -> str:
    """Look in Streamlit secrets (cloud), then environment / .env (local)."""
    try:
        val = st.secrets.get(name, "")
    except Exception:  # no secrets.toml locally
        val = ""
    return val or os.getenv(name, "")


def resolve_api_key() -> str:
    """Sidebar login: an app password unlocks the owner's key; otherwise users paste their own."""
    owner_key, password = secret("ANTHROPIC_API_KEY"), secret("APP_PASSWORD")
    if owner_key and not password:  # no password configured (e.g. local use): just use the owner's key
        return owner_key
    entry = st.text_input(
        "Password or Anthropic API key", type="password", help="Use the app password, or paste your own sk-ant-... key."
    ).strip()
    if not entry:
        return ""
    if password and owner_key and hmac.compare_digest(entry, password):
        return owner_key
    if entry.startswith("sk-ant-"):
        return entry
    st.error("Not the app password or an Anthropic API key.")
    return ""


# ---------------------------------------------------------------- rules
def norm(s: str) -> str:
    return re.sub(r"\s+", " ", str(s).upper().strip())


def load_default_rules() -> str:
    """Angela + Jason's baseline rules, shipped in the repo (default_rules.md)."""
    return DEFAULT_RULES.read_text() if DEFAULT_RULES.exists() else ""


def active_key() -> str:
    """Which rules text is in effect: the shared defaults or the user's own."""
    return "custom_rules" if st.session_state.get("use_custom") else "rules"


def known_items() -> dict:
    """Exact-match overrides parsed from lines like `- RECEIPT TEXT -> Category`."""
    found = re.findall(r"^\s*[-*]\s*(.+?)\s*->\s*(\w+)\s*$", st.session_state[active_key()], re.M)
    return {norm(k): v for k, v in found if v in CATEGORIES}


def remember(rows: pd.DataFrame):
    lines = "".join(f"\n- {r['Receipt text']} -> {r['Category']}" for _, r in rows.iterrows())
    k = active_key()
    st.session_state[k] = st.session_state[k].rstrip() + "\n" + lines
    st.session_state.saved_msg = f"Remembered {len(rows)} item(s)."


def init_state():
    st.session_state.setdefault("rules", load_default_rules())
    st.session_state.setdefault("custom_rules", "")
    for k in ("rules", "custom_rules"):  # keep values alive while their text box is hidden
        st.session_state[k] = st.session_state[k]
    st.session_state.setdefault("df", None)
    st.session_state.setdefault("tax", 0.0)


def rules_prompt() -> str:
    return st.session_state[active_key()].strip() or "(no rules yet)"


# ---------------------------------------------------------------- LLM
def prep_image(file) -> str:
    img = ImageOps.exif_transpose(Image.open(file)).convert("RGB")
    img.thumbnail((1800, 1800))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=88)
    return base64.standard_b64encode(buf.getvalue()).decode()


SYSTEM = """You read grocery receipt photos for two people splitting groceries: {a} and {b}.
Items are either "{s}" (both use it), "{b}" (mostly {b}'s) or "{a}" (mostly {a}'s).

{rules}

Return ONLY JSON, no prose:
{{"store": str, "date": str|null, "tax": number, "total": number|null,
 "items": [{{"receipt_text": str exactly as printed, "description": str (your best expansion of abbreviations),
            "price": number (line total; discounts/coupons are negative lines),
            "category": "{s}"|"{b}"|"{a}",
            "flag": bool (true if the abbreviation is cryptic or you are guessing the product or the owner)}}]}}

Rules: use known assignments for matching or similar items. Items not covered by rules default to "{s}" and flag=true
when unsure. Do not include tax, subtotal, total or payment lines as items. Merge quantity lines into one item."""
USER_TEXT = "Read this receipt."


def parse_receipt(client, file) -> dict:
    msg = client.messages.create(
        model=MODEL,
        max_tokens=8000,
        system=SYSTEM.format(a=PERSON_A, b=PERSON_B, s=SHARED, rules=rules_prompt()),
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "type": "image",
                        "source": {"type": "base64", "media_type": "image/jpeg", "data": prep_image(file)},
                    },
                    {"type": "text", "text": USER_TEXT},
                ],
            }
        ],
    )
    # The reply may start with a thinking block, so join only the text blocks.
    text = "".join(b.text for b in msg.content if b.type == "text")
    return json.loads(text[text.index("{") : text.rindex("}") + 1])


def analyze(files, api_key):
    client = anthropic.Anthropic(api_key=api_key)
    rows, tax = [], 0.0
    overrides = known_items()
    for i, f in enumerate(files, 1):
        data = parse_receipt(client, f)
        tax += float(data.get("tax") or 0)
        label = f"{i}. {data.get('store') or 'Receipt'} {data.get('date') or ''}".strip()
        for it in data["items"]:
            cat = overrides.get(norm(it["receipt_text"]), it["category"])
            known = norm(it["receipt_text"]) in overrides
            rows.append(
                {
                    "Receipt": label,
                    "Receipt text": it["receipt_text"],
                    "Description": it["description"],
                    "Price": float(it["price"]),
                    "Category": cat if cat in CATEGORIES else SHARED,
                    "Flagged": bool(it.get("flag")) and not known,
                    "Remember": False,
                }
            )
    st.session_state.df = pd.DataFrame(rows)
    st.session_state.tax = tax


# ---------------------------------------------------------------- UI
init_state()
st.title("🧾 Groceries Splitter")

with st.sidebar:
    st.header("Setup")
    api_key = resolve_api_key()

    with st.expander("Rules (collapsed)", expanded=False):
        st.caption("Plain text sent to Claude. Add lines like `- DAVID PROT BAR -> Jason` for exact receipt text.")
        st.checkbox("Use my own rules instead of the defaults", key="use_custom")
        if st.session_state.use_custom:
            st.text_area(
                "My custom rules",
                key="custom_rules",
                height=300,
                placeholder="Who owns what, e.g.\nAlice: oat milk, kombucha\nBob: chips\nEverything else is shared.",
            )
        else:
            st.text_area("Default rules (Angela & Jason)", key="rules", height=300)
            st.button("Reset to default rules", on_click=lambda: st.session_state.update(rules=load_default_rules()))
        st.download_button(
            "⬇️ Download rules (.md)",
            st.session_state[active_key()],
            "rules.md",
            help="Streamlit Cloud forgets edits on restart. To keep them, paste into default_rules.md on GitHub.",
        )

st.subheader("1. Add receipts")
files = st.file_uploader("Upload receipt photos", type=["jpg", "jpeg", "png", "webp", "heic", "heif"], accept_multiple_files=True)
cam = st.camera_input("...or take a photo")
all_files = list(files or []) + ([cam] if cam else [])

if st.button("Read receipts", type="primary", disabled=not all_files):
    if not api_key:
        st.error("Enter the app password or your Anthropic API key in the sidebar.")
    else:
        with st.spinner("Reading receipts..."):
            try:
                analyze(all_files, api_key)
            except Exception as e:
                st.error(f"Couldn't read a receipt: {e}")

df = st.session_state.df
if df is not None and not df.empty:
    st.subheader("2. Check the assignments")
    st.caption("🚩 = Claude wasn't sure. Fix any Category, tick **Remember** to teach it, then hit Save.")
    edited = st.data_editor(
        df,
        hide_index=True,
        width="stretch",
        disabled=["Receipt", "Receipt text", "Flagged"],
        column_config={
            "Category": st.column_config.SelectboxColumn(options=CATEGORIES, required=True),
            "Price": st.column_config.NumberColumn(format="$%.2f"),
            "Flagged": st.column_config.CheckboxColumn("🚩"),
            "Remember": st.column_config.CheckboxColumn("Remember", help="Save this assignment for next time"),
        },
        key="editor",
    )

    st.button(
        "💾 Save ticked items to rules",
        on_click=remember,
        args=(edited[edited["Remember"]],),
    )
    if msg := st.session_state.pop("saved_msg", None):
        st.success(msg + " They're added to the rules in the sidebar; download or copy them to keep them.")

    st.subheader("3. What to Venmo")
    c1, c2 = st.columns(2)
    split = c1.slider(f"{PERSON_A}'s share of shared items", 0, 100, 50, format="%d%%") / 100
    traveling = c2.checkbox("Traveling (sales tax applies)", help="Oregon has no sales tax")
    tax = (
        c2.number_input("Total tax (all receipts)", value=float(st.session_state.tax), step=0.01)
        if traveling
        else 0.0
    )

    sub = edited.groupby("Category")["Price"].sum().reindex(CATEGORIES, fill_value=0.0)
    total_sub = sub.sum() or 1.0
    with_tax = sub * (1 + tax / total_sub)  # tax spread proportionally
    owed = with_tax[PERSON_A] + with_tax[SHARED] * split

    st.metric(f"{PERSON_A} owes {PERSON_B}", f"${owed:,.2f}")
    summary = pd.DataFrame({"Subtotal": sub, "With tax": with_tax}).round(2)
    st.dataframe(summary, width="stretch")
    st.text_input("Venmo note", f"Groceries {pd.Timestamp.today():%m/%d}")
