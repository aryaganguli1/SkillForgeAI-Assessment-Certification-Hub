# SkillForgeAI Simple Assessment Hub

One Python web service and a SQLite database. Learners enter a name and email, choose one of five assessments, and receive a printable certificate record after passing. A private /admin page tracks who passed what and exports CSV. The verification page displays the assessment, score and date when given a certificate ID. Email addresses and learner names stay out of the public verification page.

The shipped questions are five short draft checkpoints with three questions each and an 85% threshold, which means all three answers must be correct. Pilot mode labels awards as test certificates. Run a pilot with fictional details, then review the questions and release policy before real learner use. The simplified flow uses self-reported learner identity and does not check course completion. It does not carry over the original Master qualification, capstone, reviewed exams, learner accounts, or automatic email. It records issued certificates only. The browser's Print → Save as PDF saves a copy of the result.

## Render

Upload the ZIP contents to a separate private GitHub repository or a branch for testing. Connect a Render Web Service with Python 3.12. Use the same build and start commands as the full portal.

    pip install -r requirements.txt
    uvicorn app:app --host 0.0.0.0 --port $PORT

Add the environment variables below. Leave SFA_MODE set to test during the pilot. Use a unique, randomly generated SFA_ADMIN_PASSWORD of at least 16 characters. The admin username is admin. Access /admin only over HTTPS. Leave the variable unset to disable the register routes.

    SFA_MODE=test
    SFA_DATABASE=/var/data/simple-certificates.sqlite3
    SFA_ADMIN_PASSWORD=<generate a unique secret in Render>

Mount a persistent disk at /var/data. Render requires paid compute to attach it. For a temporary free preview omit SFA_DATABASE. Render Free can reset its filesystem during deploys and restarts. Keep a CSV export and database backups before using this for real records. Start with a separate database file from the original portal. The simplified register tracks awards issued in this version.

For a local pilot, omit SFA_DATABASE and use a local Python 3.12 environment. To run locally with an admin, set SFA_ADMIN_PASSWORD as an environment variable in your terminal, then run python -m uvicorn app:app --host 127.0.0.1 --port 8000.

## Website

Add the deployed URL as an external GoDaddy navigation link after completing your test. Review the site privacy notice for learner data collection and retention before accepting real submissions.
