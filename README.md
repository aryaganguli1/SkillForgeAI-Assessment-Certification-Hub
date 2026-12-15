# SkillForgeAI Assessment & Certification Service

Working local assessment service and deployment source. This folder does not modify SkillForgeAI courses, checkout, course progress, navigation or member accounts. No credentials or live data are included.

## Implemented

- Five stage exams and a six-layer Master exam. Eligibility uses administrator-confirmed module evidence and valid stage competency credentials. Learner access is limited to the learner’s own attempts.
- Durable SQLite attempts, server deadlines, reconnect and per-answer saving with revisions. Expiry is finalised when a learner or administrator next accesses the record rather than by a background scheduler.
- Exact score arithmetic, published 85% threshold, six Master layer weights, 70% layer floors, 80% capstone floor and critical safety pass. Written grading includes six rubric dimensions. Incomplete attempts cannot earn participation.
- Separate learner, examiner and administrator interfaces, retake settings and accommodations. Review requests and administrative decisions are recorded. Examiner grade confirmation and issuer identity review precede issuance.
- QR-coded PDFs, public credential verification with names hidden by default, manual LinkedIn profile entry, explicit test credential marking, and administrative expiry, revocation and supersession. No claim of LinkedIn endorsement or third-party accreditation.
- Question editing, approval-reference entry, retirement, immutable attempt snapshots, aggregate CSV and item facility with exploratory upper/lower group contrast. A competency profile shows assessed skills. The directory contains 26 original pilot items, all seeded as drafts.

## Run locally

With Python 3.12 in a virtual environment, from this folder:

    python -m pip install -r requirements.txt
    python test_service.py

The automated test starts a local HTTP server using a temporary database and fictional identities. It does not alter the website or approve real items. For a manual local check:

    export SFA_MODE=test
    export SFA_PUBLIC_URL=http://localhost:8000
    export SFA_DATABASE="$PWD/local-testing.sqlite3"
    python app.py admin admin@example.test "Demo Administrator"
    python app.py learner learner@example.test "Demo Learner"
    python -m uvicorn app:app --host 127.0.0.1 --port 8000

Open http://localhost:8000. Provisioned passwords are entered at the prompt. On Windows, set the environment variables using PowerShell before running Python. To explore the learner journey, approve pilot items and record fictional completions from the administrator interface. Test awards have prominent test markings and cannot be shared through the LinkedIn workflow. Test and production databases are mode-bound and must remain separate.

## Integration and launch requirements

1. Keep SkillForgeAI’s public site and course repositories in place. GoDaddy Websites + Marketing supports front-end custom HTML, CSS and JavaScript sections. The assessment service needs an HTTPS application host with persistent storage. Deploy under a stable host you control and add **Assessments & Certifications** as a normal GoDaddy navigation link. The app rejects framing to protect sign-in and learner actions. Configure SFA_PUBLIC_URL as that exact HTTPS origin and SFA_DATABASE on a persistent volume outside the web root.
2. Confirm the existing learner identity and course-completion integration. Existing HTML course progress is browser-local and user-modifiable; it cannot become authoritative simply by copying browser values. If a supported identity provider or authenticated LMS is available, connect its verified accounts and completions through an approved integration. Otherwise use staff provisioned accounts, verified names and completion records with source references. The Expert program's five constituent topics are tracked separately if accepted as stage requirements.
3. Assign expert examiners to validate items, scoring rubrics, rights, accessibility, expected duration and form comparability. This package does not contain a validated 800-item bank. Production fails closed below 100 approved items per stage and 300 approved Master items. Seed items are only a starting point. Master forms use a 20-item matrix with 2 foundational, 5 intermediate, 8 advanced and 5 expert positions across the six layers. The standalone, separately timed capstone option is not implemented; the capstone is assessed within the Master timer. Exam variants are randomised and still require equating and pilot evidence before use.
4. Confirm external identity assurance, recovery and administrative MFA or supported SSO. Configure TLS proxy limits, upstream throttling, backups/restore, logging, privacy policies, retention and incident handling, and have appropriate owners review release security and accessibility. The SQLite reference fits one persistent host. A distributed deployment needs an approved database and concurrency design with load verification. The built-in PDF font primarily covers Western text; verify and configure fonts before issuing certificates requiring additional scripts or official signatures.
5. Approve appeals, retakes and record-management procedures. The application can record and close an appeal; a final score is immutable. An appeal that overturns an outcome needs additional regrade/reissue functionality or a separately approved new attempt. Incomplete attempts can use a retake; do not award participation for them.
6. Run staging acceptance with authentic users, complete a browser accessibility pass, validate QR and credential visibility at the final public URL, and publish when assessment and privacy controls are approved.

## Reference reading

- [GoDaddy Websites + Marketing custom-code limitations](https://www.godaddy.com/hi-in/help/can-i-customize-my-websites-marketing-site-42419)
- [LinkedIn profile sections](https://www.linkedin.com/help/linkedin/answer/a540837/add-sections-to-your-profile)
- [Standards for Educational and Psychological Testing](https://www.testingstandards.net/)
- [OWASP ASVS](https://owasp.org/www-project-application-security-verification-standard/)
- [NIST AI RMF](https://www.nist.gov/itl/ai-risk-management-framework)
- [ISO/IEC 42001 catalogue](https://www.iso.org/standard/42001)
- [ISO/IEC 27001 catalogue](https://www.iso.org/standard/27001)

This is a locally verified development implementation. It does not constitute a live deployment, professional psychometric validation, identity assurance, security certification or legal compliance.
