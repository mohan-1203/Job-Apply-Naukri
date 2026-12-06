<<<<<<< HEAD
# Job Apply MCP

> **An MCP-powered job search and application automation tool built with Python, Playwright, and SQLite.**

Job Apply MCP is a Python-based Model Context Protocol (MCP) server that helps automate job searching, job filtering, application form filling, and application tracking.

It integrates with multiple job portals, uses browser automation to interact with job listings and application forms, and maintains a local database to prevent duplicate applications.

The project is designed to be customizable for different candidates, experience levels, technical skills, job titles, and locations.

You can use it through an interactive CLI or connect it to an MCP-compatible AI client such as Claude Desktop or Kiro IDE.

**Important:** Job searching is implemented for eight platforms. Application automation depends on the platform-specific implementation. The integrated `auto_apply_jobs` workflow currently uses Naukri.

---

## Table of Contents

1. Features
2. Architecture
3. Supported Platforms
4. Project Structure
5. Prerequisites
6. Installation
7. Candidate Configuration
8. Customize for Your Job Profile
9. Login and Session Management
10. Run Using CLI
11. Connect to Claude Desktop
12. Connect to Kiro IDE
13. Available MCP Tools
14. Example Prompts
15. Application Safety
16. Application Tracking
17. Testing and Validation
18. Data and Privacy
19. Troubleshooting
20. Future Improvements
21. Disclaimer

---

## 1. Features

### Job Search

- Search jobs using keywords, job titles, and locations.
- Search across eight supported job portals.
- Run searches for multiple keywords.
- Use platform-specific search URL builders and scraping logic.
- Support job recency filters where implemented by the platform.
- Fetch job descriptions where supported.
- Deduplicate search results.
- Handle pagination on supported platforms.

### Job Filtering and Matching

- Match job titles against configurable target roles.
- Filter irrelevant job titles.
- Exclude unwanted keywords.
- Exclude companies configured by the candidate.
- Calculate job relevance scores using candidate profile information.
- Rank matching jobs before application processing.

### Application Automation

- Browser-based automation using Playwright.
- Platform-specific application workflows.
- Resume upload support where implemented.
- Automatic form filling using candidate configuration.
- Support for text inputs, dropdowns, and radio buttons where implemented.
- Configurable application limits.
- Per-company application limits.
- Delays between applications.
- Dry-run mode to preview applications without submitting them.

### Safe Application Handling

- Unknown or ambiguous questions are flagged for manual review rather than answered with guessed information.
- Previously tracked jobs are checked to prevent duplicate applications.
- Uncertain submission states are flagged for manual verification.
- Application processing errors are isolated so one failed job does not automatically stop the entire batch.
- Tracking errors are included in the execution summary.
- Browser cleanup errors are handled separately from application results.

### Application Tracking

- SQLite-based application history.
- Track application status.
- Store job and company information.
- Prevent repeated applications to tracked jobs.
- Review recent application activity.

### Multiple Ways to Use

- Interactive Python CLI.
- MCP server using STDIO transport.
- Integration with Claude Desktop.
- Integration with Kiro IDE.

---

## 2. Architecture

The project follows a modular architecture.

```text
                  MCP Client / CLI
                         |
                         v
                  server.py / run.py
                         |
          +--------------+--------------+
          |              |              |
          v              v              v
      Search         Filtering      Application
      Engine          Engine          Engine
          |              |              |
          v              v              v
      search.py      profile.py      apply.py
          |                             |
          v                             v
     Job Portals                   Playwright
                                        |
                                        v
                                 Application Forms
                                        |
                                        v
                                  tracker.py
                                        |
                                        v
                                   SQLite DB
```

### Main Components

| Component | Responsibility |
|---|---|
| `server.py` | MCP server and tool definitions |
| `run.py` | Interactive CLI |
| `config.py` | Configuration management |
| `tools/search.py` | Job search, platform URL builders, scraping, pagination |
| `tools/profile.py` | Candidate profile, job relevance, title filtering |
| `tools/apply.py` | Application automation and form filling |
| `tools/session.py` | Browser login and session management |
| `tools/tracker.py` | SQLite application tracking |

---

## 3. Supported Platforms

The current search implementation contains adapters for these platforms:

| Platform | Job Search |
|---|---|
| LinkedIn | Supported |
| Naukri | Supported |
| Wellfound | Supported |
| Indeed | Supported |
| Hirist | Supported |
| Glassdoor | Supported |
| Instahyre | Supported |
| Cutshort | Supported |

**Application support is platform-dependent.**

The integrated `auto_apply_jobs` MCP tool currently performs its search and application workflow through Naukri. Other application flows should only be used where their corresponding implementation is available and tested.

Job portals may change their website structure, authentication requirements, selectors, and anti-automation protections. Consequently, scraping and application workflows may need maintenance.

---

## 4. Project Structure

```text
job-apply-mcp/
│
├── server.py
│   └── MCP server entry point
│
├── run.py
│   └── Interactive CLI application
│
├── config.py
│   └── Candidate configuration loader
│
├── requirements.txt
│   └── Python dependencies
│
├── README.md
│   └── Project documentation
│
├── .gitignore
│   └── Files excluded from Git
│
└── tools/
    ├── __init__.py
    │
    ├── search.py
    │   └── Job search and platform integrations
    │
    ├── profile.py
    │   └── Candidate profile and job filtering
    │
    ├── apply.py
    │   └── Application automation and form handling
    │
    ├── session.py
    │   └── Browser login and session management
    │
    └── tracker.py
        └── Application history and SQLite tracking
```

Runtime configuration, browser sessions, and application history are stored outside the Git repository.

---

## 5. Prerequisites

Install the following before setting up the project:

- Python 3.11 or higher
- Git
- Mozilla Firefox (for the configured Firefox browser workflows)
- An account on at least one supported job portal
- An MCP-compatible client if you want to use the MCP integration

Check Python:

```bash
python --version
```

Check Git:

```bash
git --version
```

---

## 6. Installation

### Step 1: Clone the repository

```bash
git clone <YOUR_GITHUB_REPOSITORY_URL>
```

Move into the project directory:

```bash
cd Autojob-apply-mcp
```

### Step 2: Create a virtual environment

**Windows PowerShell:**

```powershell
python -m venv .venv
```

Activate it:

```powershell
.\.venv\Scripts\Activate.ps1
```

If PowerShell blocks activation, use:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

**Linux / macOS:**

```bash
python3 -m venv .venv
source .venv/bin/activate
```

### Step 3: Install dependencies

```bash
python -m pip install --upgrade pip
pip install -r requirements.txt
```

The current `requirements.txt` contains:

```text
mcp>=1.0.0
playwright>=1.40.0
```

### Step 4: Install the Playwright browser

For Firefox-based workflows:

```bash
python -m playwright install firefox
```

If your environment uses additional browser engines, install the corresponding Playwright browser as required by that workflow.

### Step 5: Verify the installation

```bash
python -c "import mcp, playwright; print('Dependencies installed successfully')"
```

---

## 7. Candidate Configuration

Each person using this project should configure their own candidate details.

The application uses a local configuration file, normally stored under:

**Windows:**

```text
%USERPROFILE%\.job-apply-mcp\config.json
```

**Linux / macOS:**

```text
~/.job-apply-mcp/config.json
```

The configuration contains candidate-specific information such as:

- Name and contact details
- Resume file path
- Current location
- Total experience
- Job portal credentials, if configured
- Preferred job locations
- Notice period
- Current and expected salary
- Technology-specific experience
- Other application form answers

Do not use another person's configuration as your own.

After starting the application, inspect the generated configuration and update its fields according to the configuration structure supported by `config.py`.

### Example candidate configuration

The following illustrates the type of information a candidate may configure. Adapt the keys to the actual configuration schema in your checked-out version.

```json
{
  "name": "Your Name",
  "email": "your.email@example.com",
  "phone": "+91XXXXXXXXXX",
  "location": "India",
  "resume_path": "C:/Users/YourName/Documents/resume.pdf",
  "experience_years": 5,

  "credentials": {
    "naukri": {
      "email": "",
      "password": ""
    },
    "linkedin": {
      "email": "",
      "password": ""
    }
  },

  "autofill": {
    "current_ctc": "8",
    "expected_ctc": "12",
    "total_experience": "5",
    "notice_period": "30 days",
    "primary_cloud": "AWS",

    "preferred_locations": [
      "Hyderabad",
      "Bangalore",
      "Pune",
      "Remote"
    ],

    "experience": {
      "python": "4",
      "aws": "3",
      "docker": "2",
      "machine learning": "3",
      "generative ai": "2",
      "rag": "2"
    },

    "avoid_companies": [],
    "certifications": []
  }
}
```

**Important:** This is an illustrative example, not a guaranteed drop-in configuration. Check `config.py` and the actual configuration model before adding fields. Never enter fake experience, certifications, or personal details.

---

## 8. Customize for Your Job Profile

The project is not restricted to one profession.

You can customize it for:

- Machine Learning Engineer
- Generative AI Engineer
- Python Developer
- Data Scientist
- Data Engineer
- DevOps Engineer
- Cloud Engineer
- Frontend Developer
- Backend Developer
- Other technical roles

### Step 1: Update your candidate profile

Open:

```text
tools/profile.py
```

Review and customize the following:

| Profile Field | Purpose |
|---|---|
| `skills` | Your technical skills |
| `target_roles` | Job titles you want |
| `default_search_keywords` | Default search keywords |
| `title_must_contain` | Relevant title matching |
| `avoid_keywords` | Job titles and descriptions to exclude |
| Experience settings | Candidate experience information |

### Example: Machine Learning Engineer

```python
skills = (
    "Python",
    "Machine Learning",
    "Deep Learning",
    "Generative AI",
    "RAG",
    "LangChain",
    "LangGraph",
    "AWS",
    "Docker",
)

target_roles = (
    "Machine Learning Engineer",
    "ML Engineer",
    "GenAI Engineer",
    "Generative AI Engineer",
    "LLM Engineer",
    "RAG Engineer",
    "AI Engineer",
    "MLOps Engineer",
)

default_search_keywords = (
    "Machine Learning Engineer",
    "GenAI Engineer",
    "LLM Engineer",
    "RAG Engineer",
    "Python AI Engineer",
)

avoid_keywords = (
    "frontend",
    "react developer",
    "angular developer",
    "helpdesk",
    "desktop support",
)
```

Use only skills and experience that accurately describe your background.

### Step 2: Update application answers

Update your candidate configuration with verified answers.

For example:

```json
{
  "current_ctc": "8",
  "expected_ctc": "12",
  "notice_period": "30 days",
  "total_experience": "5"
}
```

Do not enter answers just to make an application submit. Unknown or ambiguous questions should be reviewed manually.

---

## 9. Login and Session Management

The application uses browser sessions to access job portals.

Where supported, you can log in manually and save your session instead of storing your portal password in configuration.

Use the `save_session` MCP tool or the corresponding login functionality in the CLI.

Example Python invocation for a Naukri session:

```powershell
python -c "import asyncio; from tools.session import interactive_login; print(asyncio.run(interactive_login('naukri')))"
```

For LinkedIn:

```powershell
python -c "import asyncio; from tools.session import interactive_login; print(asyncio.run(interactive_login('linkedin')))"
```

Follow the browser instructions and complete login or OTP verification manually.

Sessions are stored locally. Do not upload session cookies or browser profiles to GitHub.

---

## 10. Run Using CLI

The project provides an interactive CLI.

Start it using:

```bash
python run.py
```

The CLI provides workflows for login, searching, application processing, and checking application status.

Use the menu displayed by your installed version to select the required operation.

Recommended first-time workflow:

1. Configure your candidate profile.
2. Set your resume path.
3. Log in to a job portal.
4. Run a job search.
5. Review matching jobs.
6. Run a dry-run preview.
7. Check the application tracker.
8. Only then consider a real application run.

---

## 11. Connect to Claude Desktop

You can connect the project to Claude Desktop through its MCP server configuration.

Open the Claude Desktop MCP configuration file.

**Windows:**

```text
%APPDATA%\Claude\claude_desktop_config.json
```

**macOS:**

```text
~/Library/Application Support/Claude/claude_desktop_config.json
```

Add the following configuration, replacing the paths with your actual project location.

### Windows example

```json
{
  "mcpServers": {
    "job-apply-mcp": {
      "command": "C:\\PATH\\TO\\Autojob-apply-mcp\\.venv\\Scripts\\python.exe",
      "args": [
        "C:\\PATH\\TO\\Autojob-apply-mcp\\server.py"
      ]
    }
  }
}
```

### Linux / macOS example

```json
{
  "mcpServers": {
    "job-apply-mcp": {
      "command": "/path/to/Autojob-apply-mcp/.venv/bin/python",
      "args": [
        "/path/to/Autojob-apply-mcp/server.py"
      ]
    }
  }
}
```

Save the file and restart Claude Desktop.

The MCP server uses STDIO transport.

---

## 12. Connect to Kiro IDE

Open the Kiro MCP configuration file:

```text
~/.kiro/settings/mcp.json
```

Add:

```json
{
  "mcpServers": {
    "job-apply-mcp": {
      "command": "C:\\PATH\\TO\\Autojob-apply-mcp\\.venv\\Scripts\\python.exe",
      "args": [
        "C:\\PATH\\TO\\Autojob-apply-mcp\\server.py"
      ],
      "disabled": false
    }
  }
}
```

Replace the paths with your local project location.

Restart or reload the MCP connection in Kiro.

---

## 13. Available MCP Tools

The current MCP server exposes seven tools.

| MCP Tool | Description |
|---|---|
| `search_jobs` | Searches job portals using keywords, location, experience, platform and recency parameters |
| `filter_jobs` | Filters and ranks job listings based on configured candidate profile |
| `get_application_status` | Retrieves application tracking information |
| `save_session` | Opens a browser login workflow and saves the platform session |
| `apply_job` | Processes an individual job application |
| `bulk_apply` | Processes a batch of job applications with configured limits and safety controls |
| `auto_apply_jobs` | Integrated Naukri search, filtering and application workflow |

The actual supported arguments and defaults are defined in `server.py`.

---

## 14. Example Prompts

After connecting the MCP server, use natural-language prompts to interact with the available tools.

### A. Search for jobs

```text
Search for Machine Learning Engineer, GenAI Engineer,
LLM Engineer and RAG Engineer jobs in India.

Use my configured candidate profile and preferred locations.

Search the available job platforms and show:
- Job title
- Company
- Location
- Experience range
- Job URL
- Match score
- Posting date, where available

Do not apply to anything.
```

### B. Filter matching jobs

```text
Use my configured candidate profile to filter the available jobs.

Prioritize relevant Machine Learning, Generative AI,
RAG and LLM engineering positions.

Exclude irrelevant job titles and companies configured
in my profile.

Show the ranked results and explain why jobs were rejected.
Do not submit applications.
```

### C. Naukri auto-apply dry run

```text
Use auto_apply_jobs to search Naukri for:

- Machine Learning Engineer
- ML Engineer
- GenAI Engineer
- Generative AI Engineer
- LLM Engineer
- RAG Engineer

Search across India.

Use my configured candidate profile.

Run with:
dry_run = true
max_applications = 10
max_per_company = 2
company_window_days = 1

Do not submit any applications.

Show the shortlisted jobs, rejected jobs,
duplicate jobs, skipped jobs and application summary.

If an application question cannot be answered
using verified profile information, require manual review.
```

### D. Review before applying

```text
Review the jobs from the previous dry run.

Show me the shortlisted jobs with their company,
title, location, salary if available, experience range,
match score and URL.

Do not submit applications yet.

Check for duplicate applications and company limits.
Identify any uncertain application questions.
```

### E. Real application run

Only after reviewing the jobs and confirming the answers:

```text
I have reviewed the shortlisted jobs and explicitly
authorize the application run.

Use the approved job list only.

Set:
dry_run = false
confirm_submit = true
max_applications = 10
max_per_company = 2
company_window_days = 1

Do not guess answers to application questions.

Pause or flag any job that requires an unknown,
ambiguous or unverified answer.

Report every submitted, skipped, failed and
uncertain application.
```

### F. Check application history

```text
Use get_application_status to show my recent
application history.

Group the results by:
- Company
- Job title
- Platform
- Application status

Highlight duplicate or uncertain submissions
that need manual verification.
```

### Prompt-writing guidelines

- Always begin with a dry run.
- Review the shortlist before submitting applications.
- Use your own verified candidate configuration.
- Never ask the AI to invent experience or certifications.
- Explicitly authorize real submissions.
- Keep application limits reasonable.

---

## 15. Application Safety

Job applications are external actions and cannot always be undone.

The project includes several safeguards.

### Dry-run mode

Application tools support preview mode.

```python
dry_run = True
```

This allows the application workflow to prepare and inspect jobs without submitting applications.

### Explicit submission confirmation

The integrated `auto_apply_jobs` workflow requires:

```python
dry_run = False
confirm_submit = True
```

Both conditions must be met before real submissions are allowed.

### Duplicate protection

Previously tracked applications are checked before processing a job.

### Per-company limits

The batch workflow supports configurable limits such as:

```python
max_applications = 10
max_per_company = 2
company_window_days = 1
```

### Unknown application questions

The automation should not guess answers to unknown or ambiguous questions.

Such questions should be flagged for manual review.

### Uncertain submission protection

If the automation clicks Apply but encounters an error before confirming the final outcome, the application may be marked uncertain.

Check the job portal's application activity before attempting it again.

---

## 16. Application Tracking

The project uses SQLite to store application history.

The tracker helps:

- Avoid duplicate applications.
- Review previously processed jobs.
- Check application status.
- Identify failed or uncertain application attempts.
- Maintain application history across runs.

The database is stored locally under the application's configuration directory.

Use:

```text
get_application_status
```

to retrieve recent application information.

Do not delete the database unless you intentionally want to remove your local tracking history.

---

## 17. Testing and Validation

The project has undergone development-time validation, including:

- Python syntax checks.
- Whole-project compilation checks.
- Application batch safety checks.
- Duplicate URL rejection checks.
- Already-tracked job rejection checks.
- Per-company application limit checks.
- Dry-run behavior checks.
- Unknown-answer safety checks.
- Application exception isolation.
- Browser cleanup error handling.
- Tracker error reporting.
- Uncertain-submission handling.

Example compilation command:

```bash
python -m compileall -q .
```

A successful compilation verifies Python syntax and compilation, not that every live job portal integration is functioning.

Browser-based application workflows should be tested individually in dry-run mode before live use.

---

## 18. Data and Privacy

Candidate information and application tracking are intended to remain on the local machine.

Typical local data includes:

| Data | Purpose |
|---|---|
| Candidate configuration | Personal details and application answers |
| Resume | Resume uploaded during applications |
| Browser sessions | Authenticated job portal sessions |
| Browser profiles | Persistent browser login state |
| SQLite database | Application history |

Typical runtime paths:

```text
~/.job-apply-mcp/
    config.json
    applications.db
    sessions/
    browser-profiles/
```

These files should not be committed to Git.

**Security recommendations:**

- Never commit passwords.
- Never commit browser cookies.
- Never commit browser profiles.
- Never commit personal resumes.
- Never commit personal application databases.
- Use environment variables or secure local configuration for sensitive credentials where supported.

---

## 19. Troubleshooting

| Problem | Suggested action |
|---|---|
| Python module not found | Activate the virtual environment and reinstall requirements |
| Playwright browser not found | Run `python -m playwright install firefox` |
| MCP server not appearing | Verify the Python executable and `server.py` paths |
| Login session expired | Run the login/session workflow again |
| CAPTCHA detected | Complete verification manually |
| Resume upload fails | Verify the resume path and file permissions |
| No jobs returned | Check the search keywords, location, login session and platform availability |
| Duplicate job detected | Check the application tracker |
| Application marked uncertain | Check the job portal's application activity before retrying |
| Search returns few jobs | Try additional relevant keywords or a wider recency window |
| Website selectors stop working | Inspect the corresponding platform scraper or application handler |

Job portals frequently change their website structure. Some failures may require updating selectors or platform-specific browser logic.

---

## 20. Future Improvements

Potential improvements include:

- Better job description extraction.
- Improved salary and experience filtering.
- More robust employment-type detection.
- Additional job portal integrations.
- More platform-specific application workflows.
- Improved application form question classification.
- Better handling of custom dropdowns and dynamic forms.
- Automated test coverage.
- More detailed application analytics.
- Configurable job matching and scoring.
- Better reporting of rejected and shortlisted jobs.

---

## 21. Disclaimer

This project is intended for personal job-search assistance and automation.

- Use it responsibly and comply with the terms and policies of each job portal.
- Automated browsing and applications may be restricted by individual platforms.
- Excessive requests may result in CAPTCHA challenges, rate limits or account restrictions.
- Always verify job details and application answers.
- Review applications before allowing real submissions.
- The author does not guarantee successful job searches or application submissions.
- You are responsible for the accuracy of the candidate information and applications submitted using this project.

---

## Contributing

Contributions and improvements are welcome.

You can contribute by:

- Fixing platform-specific search issues.
- Improving job matching.
- Adding new job portal integrations.
- Improving application form handling.
- Adding automated tests.
- Improving documentation.

Please test changes carefully before submitting a pull request.

---

**Built with Python, Playwright, SQLite and Model Context Protocol (MCP).**
=======
# Job-Apply-Naukri
>>>>>>> 5c5f57f137bcd300b18b6fd92056b04aa99f80f7
