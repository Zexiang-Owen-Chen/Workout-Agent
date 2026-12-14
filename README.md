Workout Agent
An AI-powered personal fitness assistant designed to help users track workouts, monitor recovery, record nutrition and receive personalised fitness recommendations through natural conversation.
Product Vision
Workout Agent aims to provide a personalised fitness coaching experience by combining conversational AI, structured fitness data, long-term user memory and adaptive training recommendations.
Current Development Status
The core backend infrastructure has been implemented and tested.
- SQLite database with relational constraints
- FastAPI backend with 13 API operations
- Strict input validation using Pydantic
- Internal API key authentication
- User-scoped data access
- Workout and nutrition tracking
- Conversation history storage
- Shared exercise catalogue
- Automated integration testing: 40/40 tests passed
Project Structure
Workout-Agent/
├── database.py
├── resources.py
├── crud.py
├── schemas.py
├── auth.py
├── services.py
├── main.py
├── requirements.txt
├── .env.example
├── .gitignore
└── tests/
    └── test_api.py
Local Setup
Create a virtual environment:
python -m venv .venv
Activate it on Windows PowerShell:
.\.venv\Scripts\Activate.ps1
Install dependencies:
python -m pip install -r requirements.txt
Create a local .env file using .env.example as a template.

Generate a secure API key:
python -c "import secrets; print(secrets.token_urlsafe(32))"
Set the following environment variables in .env:
WORKOUT_API_KEY=your-generated-secret-key
WORKOUT_DB_PATH=workout.db
Never commit the actual .env file or local databases.
Running the Backend
python -m uvicorn main:app --reload
The application provides:
- / — Application status
- /health — Database health check
- /docs — Interactive API documentation
- /openapi.json — OpenAPI specification
Protected API endpoints require the X-API-Key header.
Running Tests
python -m pytest -v
Tests use isolated temporary databases and do not modify the main application database.

Current verified result: 40 tests passed.
Architecture
Linq / AI Agent
       |
    FastAPI
       |
Authentication
       |
 Service Layer
    /      \
Validation  CRUD
              |
           SQLite
The AI Agent should interact with controlled service functions rather than execute arbitrary SQL.
Development Workflow
- main: shared stable branch
- owen-backend: Owen's development branch
- rohan-dev: Rohan's development branch
Changes should be developed independently, reviewed and merged through pull requests.
Development Roadmap
Phase 1 — Backend Infrastructure
- Database design
- CRUD operations
- Data validation
- Internal service authentication
- API development
- Integration testing
Status: implemented and locally tested.
Phase 2 — AI Agent and Messaging
- Linq integration
- Verified user identity mapping
- Intent recognition
- Agent tool calling
- Conversation context management
- Personalised fitness recommendations
Phase 3 — Product Integration
- End-to-end conversation flows
- Workout tracking
- Nutrition tracking
- Recovery assessment
- Adaptive recommendations
- Error handling and reliability
Phase 4 — Deployment and User Validation
- Secure deployment
- Webhook verification
- User privacy controls
- Monitoring and logging
- Real-user onboarding
- User feedback collection
Security and Current Limitations
The current backend is intended for trusted internal services. Its API key authenticates the calling service rather than individual end users.

Before public deployment, the application requires verified messaging identities, user-bound agent permissions, secure secret management, HTTPS, privacy controls and further security testing.

The existing integration tests validate core backend functionality but do not establish production readiness.
