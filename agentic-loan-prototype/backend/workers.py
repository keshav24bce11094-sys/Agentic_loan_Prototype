# backend/workers.py
"""
Worker Agents:
- Sales Agent: parses user message to extract loan amount and tenure (smart)
- Verification Agent: checks KYC from mock CRM
- Underwriting Agent: applies EY Techathon rules + computes interest rate
- Sanction Letter Agent: generates PDF sanction letter
"""

import json
import os
import re
from datetime import datetime
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

BASE_DIR = os.path.abspath(os.path.dirname(__file__))


# ----------------- Data loaders -----------------

def load_crm():
    path = os.path.join(BASE_DIR, "mock_crm.json")
    with open(path, "r") as f:
        return json.load(f)


def load_credit():
    path = os.path.join(BASE_DIR, "mock_credit.json")
    with open(path, "r") as f:
        return json.load(f)


# ----------------- Helpers: parsing amounts & tenure -----------------

def _normalize_amount(num_str: str, unit: str | None) -> int:
    """Convert '5', unit 'lakh' → 500000, etc."""
    num_str = num_str.replace(",", "").strip()
    if not num_str:
        return 0

    # allow decimal like 7.5
    try:
        base = float(num_str)
    except ValueError:
        return 0

    unit = (unit or "").lower()
    if unit in ("l", "lac", "lakh"):
        return int(base * 100000)
    if unit == "k":
        return int(base * 1000)
    return int(base)


def _extract_loan_amount_targeted(text: str) -> int | None:
    """
    Targeted patterns:
    - looking for ₹5L
    - looking for 5 lakh
    - need 7.5 lakh
    - loan of 300000
    """
    # lowercased copy for matching
    lower = text.lower()

    patterns = [
        r"(looking for|need|want|require|request|seeking|loan of|asking for)\s+₹?\s*([\d,]+(?:\.\d+)?)\s*(lakh|lac|l|k)?",
        r"₹\s*([\d,]+(?:\.\d+)?)\s*(lakh|lac|l|k)?\s*(loan|for loan)"
    ]

    for pat in patterns:
        m = re.search(pat, lower, flags=re.IGNORECASE)
        if m:
            # In pattern 1: groups (phrase, num, unit)
            # In pattern 2: groups (num, unit, 'loan')
            if len(m.groups()) >= 2:
                num = m.group(2 if "looking for" in pat else 1)
                unit = m.group(3 if "looking for" in pat else 2)
            else:
                continue

            amt = _normalize_amount(num, unit)
            if amt > 0:
                return amt

    return None


def _extract_loan_amount_fallback(text: str) -> int | None:
    """
    Generic fallback:
    - pick rupee-like amounts, ignore those near 'salary'/'ctc'
    - choose the largest remaining
    """
    tokens = text.split()
    lower_tokens = [t.lower() for t in tokens]
    candidates = []

    for i, tok in enumerate(tokens):
        t = tok.lower()
        # strip currency symbol + commas + trailing punctuation
        clean = (
            t.replace("₹", "")
             .replace(",", "")
             .strip()
        )

        # remove trailing punctuation like '.' or ','
        clean = clean.rstrip(".,;:")

        value = None

        # "5l", "5lac", "5lakh"
        m = re.match(r"^(\d+(?:\.\d+)?)(lakh|lac|l)$", clean)
        if m:
            value = _normalize_amount(m.group(1), m.group(2))
        else:
            # "5k", "50k"
            m2 = re.match(r"^(\d+(?:\.\d+)?)(k)$", clean)
            if m2:
                value = _normalize_amount(m2.group(1), m2.group(2))
            # plain big numbers like 300000
            elif clean.replace(".", "", 1).isdigit() and len(clean) >= 5:
                value = int(float(clean))

            # "5 lakh" (two tokens)
            if value is None and clean.replace(".", "", 1).isdigit() and i + 1 < len(tokens):
                nxt = lower_tokens[i + 1]
                if "lakh" in nxt or "lac" in nxt or nxt == "l":
                    value = _normalize_amount(clean, "lakh")
                elif nxt == "k":
                    value = _normalize_amount(clean, "k")

        if value is None:
            continue

        # Salary context: ignore numbers near 'salary' or 'ctc'
        start = max(0, i - 3)
        end = min(len(tokens), i + 4)
        context_words = lower_tokens[start:end]
        if any("salary" in w or "ctc" in w for w in context_words):
            continue

        candidates.append(value)

    if candidates:
        return max(candidates)
    return None


def _extract_tenure_months(text: str) -> int | None:
    """
    Extracts tenure in months:

    - "... 36 months"
    - "... for 5 years"
    - fallback small integer <= 120
    """
    # "36 months"
    m = re.search(r"(\d+)\s*(months?|mon)", text, flags=re.IGNORECASE)
    if m:
        try:
            return int(m.group(1))
        except ValueError:
            pass

    # "5 years"
    m = re.search(r"(\d+)\s*(years?|yrs?)", text, flags=re.IGNORECASE)
    if m:
        try:
            return int(m.group(1)) * 12
        except ValueError:
            pass

    # fallback: last small integer <= 120
    nums = [int(n) for n in re.findall(r"\d+", text) if 1 <= int(n) <= 120]
    if nums:
        return nums[-1]

    return None


# ----------------- Sales Agent (MAIN) -----------------

def sales_agent_collect_details(state: dict, message: str):
    """
    High-level parser for the user message.

    1. Try targeted patterns around 'looking for', 'need', 'loan of', etc.
    2. If not found, fallback to generic rupee parsing with salary-context filtering.
    3. Extract tenure in months.
    """
    text = message

    # --- 1) Targeted parse for loan amount ---
    amount = _extract_loan_amount_targeted(text)

    # --- 2) Fallback generic parse if targeted failed ---
    if amount is None:
        amount = _extract_loan_amount_fallback(text)

    # --- 3) If still nothing, fallback to previous or default demo amount ---
    if amount is None:
        amount = state.get("amount") or 100000

    # --- Tenure parse ---
    tenure = _extract_tenure_months(text)
    if tenure is None:
        tenure = state.get("tenure") or 24

    state["amount"] = amount
    state["tenure"] = tenure

    reply = (
        f"Got it — you're looking for ₹{amount} over {tenure} months. "
        "Let me quickly verify your details and check eligibility."
    )
    return reply, state


# ----------------- Verification Agent -----------------

def verification_agent(email: str):
    """
    Simulates KYC verification using mock CRM.
    """
    crm = load_crm()
    user = crm.get("users", {}).get(email)

    if not user:
        return {
            "status": "not_found",
            "message": "I couldn't find your KYC record. Please use a registered email."
        }

    return {"status": "verified", "data": user}


# ----------------- Underwriting Agent -----------------

def underwriting_agent(email: str, amount: int, tenure: int):
    """
    Applies EY Techathon underwriting rules:

    - Fetch credit score
    - If score < 700 → reject
    - If amount <= pre-approved limit → instant approval
    - If amount <= 2x pre-approved limit:
        - Compute EMI (1.5% monthly interest assumed)
        - If EMI <= 50% salary → conditional approval (need salary slip)
        - Else → reject
    - If amount > 2x pre-approved limit → reject

    Also computes indicative interest_rate based on score.
    """
    credit = load_credit()
    scores = credit.get("scores", {})
    score = scores.get(email, scores.get("default", 700))

    crm = load_crm()
    user = crm.get("users", {}).get(email, {})

    pre_limit = user.get("pre_approved_limit", 0)
    salary = user.get("salary", 0)

    # Interest rate banding
    if score >= 760:
        interest_rate = 12.0
    elif score >= 720:
        interest_rate = 13.5
    else:  # >= 700 and < 720
        interest_rate = 14.5

    # 1. Score check
    if score < 700:
        return {
            "decision": "reject",
            "reason": "Credit score below 700 threshold",
            "score": score,
            "interest_rate": None
        }

    # 2. Instant approval
    if amount <= pre_limit:
        return {
            "decision": "approve",
            "score": score,
            "pre_limit": pre_limit,
            "interest_rate": interest_rate
        }

    # 3. Conditional band: <= 2x pre-approved limit
    if amount <= 2 * pre_limit:
        emi = calculate_emi(amount, monthly_rate=0.015, months=tenure)
        if emi <= 0.5 * salary:
            return {
                "decision": "approve_conditional",
                "reason": "Within 2× pre-approved limit, EMI within 50% of salary",
                "emi": emi,
                "score": score,
                "interest_rate": interest_rate
            }
        else:
            return {
                "decision": "reject",
                "reason": "EMI exceeds 50% of salary",
                "emi": emi,
                "score": score,
                "interest_rate": interest_rate
            }

    # 4. Too high
    return {
        "decision": "reject",
        "reason": "Requested amount exceeds 2× pre-approved limit",
        "score": score,
        "interest_rate": interest_rate
    }


def calculate_emi(P: int, monthly_rate: float, months: int) -> float:
    r = monthly_rate
    n = months
    if r == 0:
        return round(P / n, 2)
    numer = P * r * (1 + r) ** n
    denom = (1 + r) ** n - 1
    emi = numer / denom
    return round(emi, 2)


# ----------------- Sanction Letter Agent -----------------

def generate_sanction_pdf(
    email: str,
    name: str,
    amount: int,
    tenure: int,
    interest_rate: float | None = None,
    out_dir: str | None = None
) -> str:
    """
    Generates a simple sanction letter PDF and returns file path.
    Includes indicative interest rate if provided.
    """
    if out_dir is None:
        out_dir = os.path.join(BASE_DIR, "generated")

    os.makedirs(out_dir, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
    safe_email = email.replace("@", "_at_").replace(".", "_")
    filename = f"sanction_{safe_email}_{timestamp}.pdf"
    path = os.path.join(out_dir, filename)

    c = canvas.Canvas(path, pagesize=A4)
    c.setFont("Helvetica-Bold", 16)
    c.drawString(50, 800, "Sanction Letter - Personal Loan")

    c.setFont("Helvetica", 12)
    c.drawString(50, 760, f"Name: {name}")
    c.drawString(50, 740, f"Email: {email}")
    c.drawString(50, 720, f"Loan Amount: ₹{amount}")
    c.drawString(50, 700, f"Tenure: {tenure} months")
    y_next = 680
    if interest_rate is not None:
        c.drawString(50, y_next, f"Indicative Interest Rate: {interest_rate}% p.a.")
        y_next -= 20

    c.drawString(50, y_next, f"Approved on: {datetime.now().strftime('%d-%b-%Y %H:%M:%S')}")

    c.drawString(50, y_next - 40, "Terms & Conditions:")
    c.setFont("Helvetica", 10)
    c.drawString(60, y_next - 60, "1. Interest rate may vary at final documentation.")
    c.drawString(60, y_next - 80, "2. This sanction is subject to successful document verification.")
    c.drawString(60, y_next - 100, "3. Please contact your relationship manager for any clarifications.")

    c.showPage()
    c.save()
    return path
