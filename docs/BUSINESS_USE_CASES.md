# KYC Sentinel: business use cases

KYC Sentinel answers one question in a few seconds, without a human: **is the person on the other side of the screen the real owner of this ID?** When it cannot answer with confidence, it hands the case to a reviewer, together with the evidence and the reasons.

The same building blocks apply to many industries: document AI (which also works on its own, without a face image), face biometrics, an optional liveness check, optional sanctions screening, cross-submission fraud intelligence, and an explainable multi-agent decision. This page maps them to the industries in our portfolio.

## Portfolio fit at a glance

Of the 22 use cases in our Agentic AI target list, KYC Sentinel is a working implementation of three:

| Priority | Industry | Use case | What KYC Sentinel demonstrates |
|---|---|---|---|
| High | Banking, Finance & FinTech | **Fraud Detection** | Catches identity fraud at onboarding: stolen IDs (the same ID number with a different face), synthetic identities (one face behind several ID numbers), repeat attempts after a rejection, bulk submissions from one address, expired, tampered or photocopied documents, and, when the optional liveness check is run, a printed picture or a screen held up to the camera or a different person at the camera. Every flag has a severity and links to the related cases. |
| High | Technology & Enterprise Automation | **Multi-Agent Systems** | Six specialised agents orchestrated with LangGraph: four (document, face match, fraud, decision) run on every submission, and two (liveness, sanctions screening) run as optional checks on request, alongside a face match added later. Each check is a small graph that re-runs the fraud and decision agents. A shared typed state, per-agent error containment, a full audit trace of every run, and live per-step progress for the user. |
| High | Technology & Enterprise Automation | **Business Process Automation** | Automates the identity check in customer onboarding: clear cases are verified or rejected in seconds, and only uncertain cases reach a human, through a review queue with the evidence and the reasons. |

The industry sections in §2 show where the same platform can be offered as a product in each target industry. They are sales opportunities for identity verification, not implementations of the other use cases on the list.

## 1. What the platform delivers

| Capability | Business value |
|---|---|
| **Automatic decisions** on clear cases | Onboarding drops from days of manual checks to seconds. Reviewers only see the ambiguous cases. |
| **Sanctions screening** | On request, from the case page or the API, an applicant is checked against the OFAC SDN list and the UN Security Council Consolidated List, with matches routed to a reviewer and never disclosed to the applicant. PEP screening is available through the licensed OpenSanctions API. |
| **OCR on its own** | A person who does not want to give a face image can still have their ID read and checked; the case goes to a reviewer, and a face image can be added later. |
| **Fraud intelligence** across submissions | Catches stolen IDs, synthetic identities (one face behind many accounts), repeat attempts after a rejection and bots that submit in bulk. A per-document check cannot see these. |
| **Explainable outcomes** | Every decision lists its reasons and the checks behind them, which supports regulatory audits, customer disputes and internal QA. |
| **Privacy by design** | Data minimisation, hashed identifiers, right to erasure. No image leaves your infrastructure. |
| **Configurable risk appetite** | Approval and rejection thresholds, age limits and velocity limits are configuration, not code. |
| **On-premise or private cloud** | Runs on CPU, on a single server, with no GPU or cloud service needed. Suits data-residency requirements. |
| **API first** | Drops into an existing web or mobile onboarding flow with one REST call. |

## 2. Industry use cases

### 2.1 Banking, finance and FinTech (high priority)

*Portfolio focus: fraud detection, credit risk.*

| Use case | How KYC Sentinel is used |
|---|---|
| **Digital account opening (eKYC)** | Customers open accounts remotely. Verified customers proceed at once; the manual-review queue handles the rest. |
| **Loan and BNPL applications** | Verify the applicant before credit scoring, which stops synthetic-identity loan fraud. `FACE_REUSED_WITH_DIFFERENT_ID` exposes one person applying under many identities. |
| **Wallet and remittance limits** | Raise transaction limits only after identity verification, as tiered KYC requires. |
| **Account recovery and SIM-swap defence** | Ask for a live check before a password reset or a new device. The optional liveness check, run on the customer's case, catches a printed photo or a screen held up to the camera, and compares the live face with the one stored for the case; for high-value accounts add certified liveness and injection-attack detection (see §5). |
| **AML refresh** | Re-verify customers periodically, or when their risk profile changes. |

**Fraud it stops:**

- stolen or borrowed IDs (`FACE_MISMATCH`, `DUPLICATE_ID_DIFFERENT_FACE`),
- photo and screen presentation attacks, when the optional liveness check is run (recaptures go to manual review; a different person at the camera is rejected),
- sanctioned persons opening accounts, when the sanctions check is run (OFAC and UN lists, routed to a compliance reviewer),
- tampered documents (MRZ checksums and consistency checks),
- bulk application attacks (velocity, resubmission after rejection).

**Regulatory fit:** customer due diligence under KYC and AML rules, including sanctions screening against the OFAC SDN list and the UN Security Council Consolidated List. PEP screening is available through the OpenSanctions API, which needs a commercial licence. Screening results are never shown to the applicant, which avoids tipping-off. The auditable decision trail and reviewer audit log support compliance reviews. Liveness and screening are optional checks in the MVP: a regulated flow should run both on every case. Local regulations differ, and many require certified (ISO/IEC 30107-3) liveness detection, which the MVP's check is not (see §5).

### 2.2 Cybersecurity and IT (high priority)

*Portfolio focus: automated threat detection, incident response.*

| Use case | How KYC Sentinel is used |
|---|---|
| **High-assurance identity proofing** | Verify employees and contractors before issuing credentials, VPN access or privileged accounts (NIST SP 800-63A style proofing). |
| **Help-desk social-engineering defence** | Before IT resets MFA or a password over the phone, verify the caller through your own app and the API, with a liveness check against the stored face. This defeats voice-phishing attacks on the help desk. |
| **Step-up verification** | Trigger a live re-check when risky behaviour is detected, such as a new country, a new device or a large data export. |
| **Fraud signals for the SOC** | Fraud flags (`HIGH_VELOCITY`, `FACE_REUSED_WITH_DIFFERENT_ID`, `DUPLICATE_ID_DIFFERENT_FACE`) are structured events that a SIEM or an AI SOC analyst can correlate with other telemetry. |

### 2.3 Healthcare and life sciences (high priority)

*Portfolio focus: clinical documentation, medical assistants.*

| Use case | How KYC Sentinel is used |
|---|---|
| **Telehealth patient verification** | Confirm that the patient in the video consultation is the insured person, which prevents insurance fraud and prescription abuse. |
| **Patient-portal enrolment** | Verify identity before granting online access to medical records. |
| **Controlled-substance e-prescriptions** | Strong identity checks for prescriptions that carry abuse risk. |
| **Clinical-trial enrolment** | Make sure each participant enrols only once (face-reuse detection) and meets the age criteria. |
| **Clinician credentialing** | Verify the identity of locum or remote clinicians during onboarding. |

Privacy features matter most here: the minimal evidence that is kept, the erasure endpoint, and processing that stays on your own servers.

### 2.4 Technology and enterprise automation (high priority)

*Portfolio focus: multi-agent systems, business process automation.*

KYC Sentinel is itself a **reference architecture for production multi-agent systems**:

- specialised agents orchestrated as a LangGraph graph,
- typed contracts between agents,
- each agent's failures contained,
- a deterministic policy layer for decisions that matter,
- every outcome explained with its reasons,
- full traces for every run.

| Use case | How KYC Sentinel is used |
|---|---|
| **Remote employee onboarding (HR)** | Verify a new hire's identity and right-to-work document before the first day, without an office visit. |
| **Vendor and partner onboarding** | Verify the directors or signatories of new suppliers, as part of procure-to-pay automation. |
| **Document-processing pipelines** | The document agent (detection, OCR, layout-aware extraction, MRZ validation) can be reused for invoices, forms and certificates. |
| **Human-in-the-loop automation pattern** | The verified / review / rejected triage with a review queue generalises to any automated decision. |

### 2.5 Retail and e-commerce (medium priority)

| Use case | How KYC Sentinel is used |
|---|---|
| **Age-restricted goods** | Alcohol, tobacco, vaping products and some games: the age check uses `MIN_AGE_YEARS`. |
| **Marketplace seller verification** | Verify sellers before payouts, and detect banned sellers who return under a new identity through face reuse. |
| **High-value purchases and returns fraud** | Verify the identity for luxury goods, electronics, or refunds above a set amount. |
| **Rental and sharing platforms** | Verify renters of cars, equipment or apartments, and match the face to the ID at pick-up. |

### 2.6 Logistics and supply chain (medium priority)

| Use case | How KYC Sentinel is used |
|---|---|
| **Driver and courier onboarding** | Verify gig drivers' identities. Periodic liveness checks against the stored face prevent account sharing, where one verified driver lends the account to someone unverified. |
| **Proof of identity at delivery** | For high-value or regulated deliveries, verify the recipient's ID with a face check. |
| **Warehouse and yard access** | Verify temporary workers and visiting truck drivers before granting site access. |

### 2.7 Manufacturing and industrial automation (medium priority)

| Use case | How KYC Sentinel is used |
|---|---|
| **Contractor and visitor access** | Verify contractors at restricted plants and sites, and keep an audit log of who was verified. |
| **Computer-vision reuse** | The card-detection and image-quality modules (contour and perspective rectification, blur, exposure and saturation analysis) transfer directly to label inspection and visual quality-control tasks. |

## 3. Integration patterns

| Pattern | Fits | How |
|---|---|---|
| **Hosted console** | Branches, agents, back offices | Staff sign in to the KYC Sentinel console and run each verification with the person present: ID first, then the face image (or skip it), then the optional liveness and sanctions checks. Reviewers work the results in the same console. There is no public applicant page; looking results up by your own customer reference is on the roadmap. |
| **Backend-to-backend API** | Banks, fintech, enterprise | Your app captures the document and, usually, a selfie, and your server calls `POST /verifications` with an API key and `REQUIRE_API_KEY=true`, then the optional checks it needs. See [API.md §6](API.md#6-integrating-from-your-backend-partner-api). |
| **Mobile SDK (roadmap)** | Native apps | A native camera capture module for the document and the selfie, with on-device certified liveness |
| **Step-up / re-verification** | Account recovery, high-risk actions | Run the liveness check on the customer's original case, which compares live camera frames with the stored face. A dedicated re-verification endpoint, outside the original case, is on the roadmap. |
| **Batch / back-office** | Re-checking existing customers | Submit stored documents and selfies through the same API; reviewers work the queue. |

## 4. Value model

Use this model with **your own** figures. The values below are placeholders to show the calculation, not benchmarks.

| Input | Symbol | Example (assumption) |
|---|---|---|
| Verifications per month | V | 20,000 |
| Cost of one manual verification (analyst time) | Cₘ | 2.00 |
| Share decided automatically (`auto_decision_rate` on the dashboard) | a | measure in a pilot |
| Fraud losses avoided per month | F | measure in a pilot |

```
Monthly saving ≈ V × a × Cₘ + F − (infrastructure + review-tool costs)
```

The dashboard reports `auto_decision_rate`, the counts per status and the top fraud flags from day one, so a 2–4 week pilot gives you the real `a` and fraud-mix figures for this calculation.

**Non-financial value:**

- onboarding completes in minutes instead of days, so fewer applicants abandon,
- decisions are consistent and explainable,
- reviewers spend their time on the hard cases.

## 5. Deployment readiness and what to add per industry

| Need | MVP status | Add for production |
|---|---|---|
| Regulated eKYC (banking) | Strong base: optional liveness check (catches recaptures and a different person at the camera) and optional sanctions screening (OFAC, UN) | Running both checks on every case, ISO/IEC 30107-3 certified liveness and injection-attack detection (the check does not stop a deepfake or frames injected through a virtual camera), licensed PEP data (for example OpenSanctions), scheduled re-screening, NFC chip reading for ePassports, local regulator approval, accuracy and bias evaluation on local documents |
| Workforce identity (cyber, HR) | Ready for pilots | SSO and IdP integration (Okta, Entra ID), the step-up endpoint |
| Healthcare | Ready for pilots | HIPAA or GDPR data-processing agreements, the hosting region, retention policies |
| High volume (marketplaces, logistics) | Single node | Horizontal scaling, a job queue and webhooks ([ARCHITECTURE.md §8](ARCHITECTURE.md#8-deployment)) |
| New countries | PK, IN and AE ID formats plus ICAO MRZ | Add each country's ID formats and labels; optionally train YOLO on local documents |

## 6. Why this project is a strong portfolio piece

- **The whole AI product lifecycle:** computer vision, OCR, biometrics and multi-agent orchestration, plus a web app, an API, a database, tests, CI and documentation.
- **Responsible AI in practice:** a deterministic decision layer, explainability, privacy, no tipping-off, documented model and data licences, measured accuracy and its caveats.
- **Built to adapt:** pluggable models (YOLO, PaddleOCR, ArcFace, a certified liveness model) and screening providers, configurable policy, and a documented way to add new agents ([AGENTS.md §8](AGENTS.md#8-extending-the-pipeline)).
