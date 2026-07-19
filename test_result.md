#====================================================================================================
# START - Testing Protocol - DO NOT EDIT OR REMOVE THIS SECTION
#====================================================================================================

# THIS SECTION CONTAINS CRITICAL TESTING INSTRUCTIONS FOR BOTH AGENTS
# BOTH MAIN_AGENT AND TESTING_AGENT MUST PRESERVE THIS ENTIRE BLOCK

# Communication Protocol:
# If the `testing_agent` is available, main agent should delegate all testing tasks to it.
#
# You have access to a file called `test_result.md`. This file contains the complete testing state
# and history, and is the primary means of communication between main and the testing agent.
#
# Main and testing agents must follow this exact format to maintain testing data. 
# The testing data must be entered in yaml format Below is the data structure:
# 
## user_problem_statement: {problem_statement}
## backend:
##   - task: "Task name"
##     implemented: true
##     working: true  # or false or "NA"
##     file: "file_path.py"
##     stuck_count: 0
##     priority: "high"  # or "medium" or "low"
##     needs_retesting: false
##     status_history:
##         -working: true  # or false or "NA"
##         -agent: "main"  # or "testing" or "user"
##         -comment: "Detailed comment about status"
##
## frontend:
##   - task: "Task name"
##     implemented: true
##     working: true  # or false or "NA"
##     file: "file_path.js"
##     stuck_count: 0
##     priority: "high"  # or "medium" or "low"
##     needs_retesting: false
##     status_history:
##         -working: true  # or false or "NA"
##         -agent: "main"  # or "testing" or "user"
##         -comment: "Detailed comment about status"
##
## metadata:
##   created_by: "main_agent"
##   version: "1.0"
##   test_sequence: 0
##   run_ui: false
##
## test_plan:
##   current_focus:
##     - "Task name 1"
##     - "Task name 2"
##   stuck_tasks:
##     - "Task name with persistent issues"
##   test_all: false
##   test_priority: "high_first"  # or "sequential" or "stuck_first"
##
## agent_communication:
##     -agent: "main"  # or "testing" or "user"
##     -message: "Communication message between agents"

# Protocol Guidelines for Main agent
#
# 1. Update Test Result File Before Testing:
#    - Main agent must always update the `test_result.md` file before calling the testing agent
#    - Add implementation details to the status_history
#    - Set `needs_retesting` to true for tasks that need testing
#    - Update the `test_plan` section to guide testing priorities
#    - Add a message to `agent_communication` explaining what you've done
#
# 2. Incorporate User Feedback:
#    - When a user provides feedback that something is or isn't working, add this information to the relevant task's status_history
#    - Update the working status based on user feedback
#    - If a user reports an issue with a task that was marked as working, increment the stuck_count
#    - Whenever user reports issue in the app, if we have testing agent and task_result.md file so find the appropriate task for that and append in status_history of that task to contain the user concern and problem as well 
#
# 3. Track Stuck Tasks:
#    - Monitor which tasks have high stuck_count values or where you are fixing same issue again and again, analyze that when you read task_result.md
#    - For persistent issues, use websearch tool to find solutions
#    - Pay special attention to tasks in the stuck_tasks list
#    - When you fix an issue with a stuck task, don't reset the stuck_count until the testing agent confirms it's working
#
# 4. Provide Context to Testing Agent:
#    - When calling the testing agent, provide clear instructions about:
#      - Which tasks need testing (reference the test_plan)
#      - Any authentication details or configuration needed
#      - Specific test scenarios to focus on
#      - Any known issues or edge cases to verify
#
# 5. Call the testing agent with specific instructions referring to test_result.md
#
# IMPORTANT: Main agent must ALWAYS update test_result.md BEFORE calling the testing agent, as it relies on this file to understand what to test next.

#====================================================================================================
# END - Testing Protocol - DO NOT EDIT OR REMOVE THIS SECTION
#====================================================================================================



#====================================================================================================
# Testing Data - Main Agent and testing sub agent both should log testing data below this section
#====================================================================================================
user_problem_statement: 5-feature batch (2026-07 fork): 1) Email/password JWT-style auth alongside Google (same email = same account, no email verification), 2) Stripe card payments at checkout (auto-verify on payment, card fee 2.9%+$0.30 added to total, admin-configurable), 3) Standalone Lab Results page (header link) + separate admin Lab Results upload tab (removed from product pages), 4) Standalone Peptide Calculator page (header link, defaults 0, removed from product pages, small link on product page), 5) E-transfer settings restricted to Super/General admins only.

backend:
  - task: "Email/password auth (register/login/lockout/account linking)"
    implemented: true
    working: true
    file: "backend/server.py"
    stuck_count: 0
    priority: "high"
    needs_retesting: false
    status_history:
      - working: true
        agent: "main"
        comment: "Curl-verified: register 200 + cookie session, /me 200, dup register 400, wrong pw 401, google-only account 400 w/ hint, login 200. Sessions reuse user_sessions collection."
  - task: "Stripe card payments (checkout session, status poll, webhook, auto-verify fulfillment)"
    implemented: true
    working: true
    file: "backend/server.py"
    stuck_count: 0
    priority: "high"
    needs_retesting: true
    status_history:
      - working: true
        agent: "main"
        comment: "Curl-verified session creation (real Stripe sandbox URL returned), status poll pending, foreign-order 403. Full payment e2e (test card 4242) needs browser testing. Order flow: payment_method=card -> status awaiting_payment -> paid -> auto 'verified' (stock decrement + points + verified email)."
  - task: "Lab results endpoints (GET /api/lab-results, POST/DELETE /api/admin/products/{id}/lab-result)"
    implemented: true
    working: true
    file: "backend/server.py"
    stuck_count: 0
    priority: "medium"
    needs_retesting: true
    status_history:
      - working: true
        agent: "main"
        comment: "GET verified (1 product w/ lab result). Admin upload/delete need multipart testing."
  - task: "E-transfer settings restricted to super/general admin (PUT /api/admin/settings)"
    implemented: true
    working: true
    file: "backend/server.py"
    stuck_count: 0
    priority: "medium"
    needs_retesting: false
    status_history:
      - working: true
        agent: "main"
        comment: "Curl-verified: regular admin changing etransfer_name -> 403; unchanged save 200; general admin save 200."

frontend:
  - task: "Auth page /login (tabs signin/signup + Google button, ?next= redirect)"
    implemented: true
    working: "NA"
    file: "frontend/src/pages/AuthPage.js"
    stuck_count: 0
    priority: "high"
    needs_retesting: true
  - task: "Checkout payment method picker + card fee row + Stripe redirect"
    implemented: true
    working: "NA"
    file: "frontend/src/pages/Checkout.js"
    stuck_count: 0
    priority: "high"
    needs_retesting: true
  - task: "OrderConfirmation payment polling / Pay Now retry / card fee row"
    implemented: true
    working: "NA"
    file: "frontend/src/pages/OrderConfirmation.js"
    stuck_count: 0
    priority: "high"
    needs_retesting: true
  - task: "Standalone Lab Results page + Navbar links + mobile menu"
    implemented: true
    working: "NA"
    file: "frontend/src/pages/LabResults.js"
    stuck_count: 0
    priority: "medium"
    needs_retesting: true
  - task: "Standalone Calculator page (defaults 0) + product page link, calculator tab removed"
    implemented: true
    working: "NA"
    file: "frontend/src/pages/CalculatorPage.js"
    stuck_count: 0
    priority: "medium"
    needs_retesting: true
  - task: "Admin Lab Results tab (upload/replace/remove per product)"
    implemented: true
    working: "NA"
    file: "frontend/src/pages/admin/AdminLabResults.js"
    stuck_count: 0
    priority: "medium"
    needs_retesting: true
  - task: "AdminSettings: e-transfer card hidden for non-super admins + Card Payments fee card"
    implemented: true
    working: "NA"
    file: "frontend/src/pages/admin/AdminSettings.js"
    stuck_count: 0
    priority: "medium"
    needs_retesting: true

test_plan:
  current_focus:
    - "Stripe card payment full e2e with test card 4242"
    - "Auth page signin/signup flows"
    - "Admin lab results upload"
  stuck_tasks: []
  test_all: false
  test_priority: "high_first"

agent_communication:
  - agent: "main"
    message: "5-feature batch implemented. Backend curl-tested (auth, settings guard, lab-results GET, stripe session create). Turnstile is ACTIVE - to place orders via automation, temporarily blank TURNSTILE_SECRET_KEY in backend/.env + REACT_APP_TURNSTILE_SITE_KEY in frontend/.env, restart, then RESTORE both (secret=0x4AAAAAADuKqrFwE3MoDlaazP88JeKHhOA, site=0x4AAAAAADuKqrcf3Xy5GHPH) and restart after. Stripe test card 4242 4242 4242 4242, any future expiry/CVC. RESEND_API_KEY is live - real emails only deliver externally; do not spam."
