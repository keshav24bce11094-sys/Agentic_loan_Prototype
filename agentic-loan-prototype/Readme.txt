Agentic Loan Prototype (LangChain agentic implementation) - README
Tech Stack:
- Backend: Python, FastAPI
- Frontend: Plain HTML + JS
- PDF: reportlab

Agentic Design:
- Master Agent = /chat endpoint orchestrator
- Worker Agents:
  - Sales Agent (workers.sales_agent_collect_details)
  - Verification Agent (workers.verification_agent)
  - Underwriting Agent (workers.underwriting_agent)
  - Sanction Letter Agent (workers.generate_sanction_pdf)

How to run:
1) Create virtualenv:
   python -m venv venv
   # Windows:
   venv\\Scripts\\activate
   # macOS/Linux:
   source venv/bin/activate

2) Install requirements:
   pip install -r requirements.txt

3) (Optional but recommended) Set OpenAI key for ChatOpenAI:
   export OPENAI_API_KEY="sk-..."
   # Windows PowerShell:
   $env:OPENAI_API_KEY="sk-..."

4) Start backend:
   cd backend
   uvicorn main:app --reload --port 8000

5) Open frontend:
   Option A: open frontend/index.html directly in your browser.
   Option B: serve it: cd frontend && python -m http.server 8080 and open http://127.0.0.1:8080

6) Demo:
   - Email: rohit@example.com
   - Message: I need ₹100000 for 24 months
   - Conditional test: request > pre-approved limit (e.g., request ₹220000 for rohit@example.com) to see conditional flow.
   - Low-score rejection: use anya@example.com (score 650) to see rejection flow.

Notes:
- If you set OPENAI_API_KEY, the Master Agent will use ChatOpenAI to orchestrate Tools and produce higher-quality conversational responses.
- The code is structured so you can replace the LangChain Tools with CrewAI/LangGraph agent calls later.
