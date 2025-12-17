# backend/main.py
"""
Master Agent (Orchestrator) in plain Python:

Flow:
1. Sales Agent → extract loan amount + tenure
2. Verification Agent → KYC from mock CRM
3. Underwriting Agent → apply EY rules, compute interest rate
4. If approved → Sanction Agent generates PDF
5. If conditional → ask for salary slip upload, then approve on upload

Also includes:
- POST /register to onboard or update customers
  (adds/overwrites mock_crm.json + mock_credit.json, computes pre-approved limit internally)
- POST /upload-profile-salary to attach salary slip during registration/update
"""

from fastapi import FastAPI, UploadFile, File, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
import os
import json

from workers import (
    sales_agent_collect_details,
    verification_agent,
    underwriting_agent,
    generate_sanction_pdf,
)

BASE_DIR = os.path.abspath(os.path.dirname(__file__))

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# STATE: session_id -> dict
STATE: dict[str, dict] = {}


# ------------------------ REGISTER ENDPOINT ------------------------ #

@app.post("/register")
async def register(payload: dict):
    """
    Registers or updates a customer into mock_crm.json and mock_credit.json.

    Expected JSON payload:
    {
      "email": "user@example.com",
      "name": "User Name",
      "phone": "9999999999",
      "city": "Mumbai",
      "salary": 60000,
      "score": 720          # optional, default 720 if not given
    }

    Note: pre_approved_limit is NOT provided by the user.
    It is computed internally as 3x monthly salary (simple Offer Mart logic).
    """
    email = (payload.get("email") or "").strip()
    name = (payload.get("name") or "").strip()
    phone = (payload.get("phone") or "").strip()
    city = (payload.get("city") or "").strip()

    if not email or not name:
        return {
            "status": "error",
            "message": "Email and name are mandatory for registration."
        }

    # Parse salary safely
    try:
        salary = int(payload.get("salary", 0))
    except ValueError:
        return {
            "status": "error",
            "message": "Salary must be a valid number."
        }

    # Simple internal pre-approved limit rule (e.g. 3x monthly salary)
    pre_limit = salary * 3 if salary > 0 else 0

    score = payload.get("score")
    try:
        score = int(score) if score is not None else 720
    except ValueError:
        score = 720

    # --- Update mock_crm.json ---
    crm_path = os.path.join(BASE_DIR, "mock_crm.json")
    if os.path.exists(crm_path):
        with open(crm_path, "r") as f:
            crm = json.load(f)
    else:
        crm = {"users": {}}

    if "users" not in crm:
        crm["users"] = {}

    is_new = email not in crm["users"]

    crm["users"][email] = {
        "name": name,
        "phone": phone,
        "city": city,
        "salary": salary,
        "pre_approved_limit": pre_limit
    }

    with open(crm_path, "w") as f:
        json.dump(crm, f, indent=2)

    # --- Update mock_credit.json ---
    credit_path = os.path.join(BASE_DIR, "mock_credit.json")
    if os.path.exists(credit_path):
        with open(credit_path, "r") as f:
            credit = json.load(f)
    else:
        credit = {"scores": {}}

    if "scores" not in credit:
        credit["scores"] = {}

    credit["scores"][email] = score

    with open(credit_path, "w") as f:
        json.dump(credit, f, indent=2)

    if is_new:
        msg = (
            f"Registration successful for {email}. "
            f"An internal pre-approved limit has been generated based on your salary."
        )
    else:
        msg = (
            f"Profile updated for {email}. "
            f"Your new salary has been used to refresh your internal pre-approved limit."
        )

    return {
        "status": "ok",
        "message": msg,
        "email": email,
        "is_new": is_new,
        "derived_pre_approved_limit": pre_limit
    }


# ------------- PROFILE SALARY SLIP UPLOAD (REG/UPDATE) ------------- #

@app.post("/upload-profile-salary")
async def upload_profile_salary(
    file: UploadFile = File(...),
    email: str = Query(...)
):
    """
    Uploads a salary slip for registration/update.
    This does NOT depend on underwriting state.
    It simply stores the file as a profile document.
    """
    if not email:
        return {
            "status": "error",
            "message": "Email is required to attach a salary slip."
        }

    save_dir = os.path.join(BASE_DIR, "generated")
    os.makedirs(save_dir, exist_ok=True)
    safe_email = email.replace("@", "_at_").replace(".", "_")
    save_path = os.path.join(save_dir, f"profile_salary_{safe_email}.pdf")

    with open(save_path, "wb") as f:
        f.write(await file.read())

    return {
        "status": "ok",
        "message": f"Salary slip attached successfully for {email}.",
        "path": save_path
    }


# ------------------------ CHAT (MASTER AGENT) ------------------------ #

@app.post("/chat")
async def chat(payload: dict):
    """
    Master Agent endpoint.
    payload = { "session_id": "demo1", "email": "...", "message": "..." }
    """
    session_id = payload.get("session_id", "default")
    email = (payload.get("email") or "").strip()
    message = (payload.get("message") or "").strip()

    if not email:
        return {
            "reply": "Please enter your registered email id to continue.",
            "status": "need_email",
        }

    # Initialize session state
    state = STATE.setdefault(
        session_id,
        {
            "email": email,
            "conversation": [],
            "amount": None,
            "tenure": None,
        },
    )

    # -------- Sales Agent: parse message --------
    sales_reply, state = sales_agent_collect_details(state, message)
    state["conversation"].append({"agent": "sales", "text": sales_reply})

    # -------- Verification Agent: KYC --------
    verif = verification_agent(email)
    if verif["status"] != "verified":
        state["conversation"].append(
            {"agent": "verification", "text": verif["message"]}
        )
        return {
            "reply": verif["message"],
            "status": "need_kyc",
        }

    user = verif["data"]
    state["conversation"].append(
        {"agent": "verification", "text": "KYC verified successfully."}
    )

    amount = state["amount"]
    tenure = state["tenure"]

    # -------- Underwriting Agent: rules --------
    uw = underwriting_agent(email, amount, tenure)
    state["conversation"].append({"agent": "underwriting", "text": json.dumps(uw)})

    decision = uw.get("decision")
    interest_rate = uw.get("interest_rate")

    # -------- Rejection --------
    if decision == "reject":
        reply = (
            f"Unfortunately, we are unable to approve your loan request. "
            f"Reason: {uw.get('reason')}."
        )
        return {
            "reply": reply,
            "status": "rejected",
            "details": uw,
        }

    # -------- Instant approval --------
    if decision == "approve":
        pdf_path = generate_sanction_pdf(
            email=email,
            name=user.get("name", "Customer"),
            amount=amount,
            tenure=tenure,
            interest_rate=interest_rate,
        )
        filename = os.path.basename(pdf_path)
        sanction_url = f"/sanction/{filename}"

        reply = (
            "Great news! Your loan is instantly approved based on your profile.\n"
            f"Amount: ₹{amount} | Tenure: {tenure} months | "
            f"Indicative Interest Rate: {interest_rate}% p.a.\n"
            "Use the button below to download your sanction letter."
        )
        return {
            "reply": reply,
            "status": "approved",
            "sanction_url": sanction_url,
        }

    # -------- Conditional approval --------
    if decision == "approve_conditional":
        state["pending_conditional"] = {
            "email": email,
            "name": user.get("name", "Customer"),
            "amount": amount,
            "tenure": tenure,
            "emi": uw.get("emi"),
            "interest_rate": interest_rate,
        }
        reply = (
            "You are conditionally eligible for this loan.\n"
            f"Requested amount: ₹{amount} over {tenure} months.\n"
            f"Estimated EMI: ₹{uw.get('emi')} per month at an indicative "
            f"interest rate of {interest_rate}% p.a.\n"
            "Please upload your latest salary slip so we can complete final approval."
        )
        return {
            "reply": reply,
            "status": "conditional",
            "details": uw,
        }

    # -------- Fallback --------
    return {
        "reply": "Sorry, something went wrong while processing your request.",
        "status": "error",
        "details": uw,
    }


# ------------------------ SALARY UPLOAD (CONDITIONAL) ------------------------ #

@app.post("/upload-salary")
async def upload_salary(
    file: UploadFile = File(...),
    email: str = Query(...),
    session_id: str = Query("default"),
):
    """
    Salary slip upload endpoint for CONDITIONAL APPROVAL.
    If there is a pending conditional loan, we treat upload as passed and approve.
    """
    # Save uploaded file (for realism)
    save_dir = os.path.join(BASE_DIR, "generated")
    os.makedirs(save_dir, exist_ok=True)
    safe_email = email.replace("@", "_at_").replace(".", "_")
    save_path = os.path.join(save_dir, f"conditional_salary_{safe_email}.pdf")
    with open(save_path, "wb") as f:
        f.write(await file.read())

    state = STATE.get(session_id)
    if not state or "pending_conditional" not in state:
        return {
            "status": "no_pending",
            "reply": "No conditional loan pending for this session.",
        }

    pend = state["pending_conditional"]

    pdf_path = generate_sanction_pdf(
        email=pend["email"],
        name=pend["name"],
        amount=pend["amount"],
        tenure=pend["tenure"],
        interest_rate=pend.get("interest_rate"),
    )
    filename = os.path.basename(pdf_path)
    sanction_url = f"/sanction/{filename}"

    del state["pending_conditional"]

    reply = (
        "Thank you. We’ve verified your salary slip and your loan is now fully approved.\n"
        "Use the button below to download your sanction letter."
    )

    return {
        "status": "approved",
        "reply": reply,
        "sanction_url": sanction_url,
    }


# ------------------------ FILE & MOCK APIs ------------------------ #

@app.get("/sanction/{filename}")
async def serve_sanction(filename: str):
    path = os.path.join(BASE_DIR, "generated", filename)
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(path, media_type="application/pdf", filename=filename)


@app.get("/mock-crm/{email}")
async def mock_crm(email: str):
    path = os.path.join(BASE_DIR, "mock_crm.json")
    with open(path, "r") as f:
        crm = json.load(f)
    user = crm.get("users", {}).get(email)
    if not user:
        return {"found": False}
    return {"found": True, "data": user}


@app.get("/mock-credit/{email}")
async def mock_credit(email: str):
    path = os.path.join(BASE_DIR, "mock_credit.json")
    with open(path, "r") as f:
        credit = json.load(f)
    scores = credit.get("scores", {})
    score = scores.get(email, scores.get("default", 700))
    return {"score": score}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
