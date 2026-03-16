# Google Workspace Setup Guide

Connect the gworkspace-agent to your Google account for read-only access to Gmail, Drive, Docs, and Sheets.

## Who Can Do This?

| Scenario | Who can set it up? | Auth method |
|---|---|---|
| **Personal Gmail** | Any user | OAuth2 refresh token (Option A) |
| **Google Workspace** — user has GCP access | Any user | OAuth2 refresh token (Option A) |
| **Google Workspace** — org-managed | **Workspace Super Admin** | WIF + domain-wide delegation (Option B) |

---

## Option A: OAuth2 Refresh Token (Personal Gmail / Individual User)

**No admin needed.** Any user with a Google account can do this.

### 1. Create a Google Cloud Project

Go to [console.cloud.google.com/projectcreate](https://console.cloud.google.com/projectcreate) and create a new project.

### 2. Enable APIs

Enable these 4 APIs in your project:

- [Gmail API](https://console.cloud.google.com/apis/library/gmail.googleapis.com)
- [Google Drive API](https://console.cloud.google.com/apis/library/drive.googleapis.com)
- [Google Docs API](https://console.cloud.google.com/apis/library/docs.googleapis.com)
- [Google Sheets API](https://console.cloud.google.com/apis/library/sheets.googleapis.com)

### 3. Configure OAuth Consent Screen

- **External** (personal Gmail) or **Internal** (Google Workspace)
- Add scopes: `gmail.readonly`, `drive.readonly`, `spreadsheets.readonly`, `documents.readonly`
- External only: add yourself as a test user

### 4. Create OAuth Credentials

- Go to [APIs & Services → Credentials](https://console.cloud.google.com/apis/credentials)
- Create an **OAuth 2.0 Client ID** → **Desktop application**
- Download the `client_secrets.json` file

### 5. Run the Setup Script

```bash
pip install google-auth-oauthlib
python scripts/google-auth-setup.py --client-secrets /path/to/client_secrets.json
```

This opens a browser for OAuth consent, then prints the credentials.

### 6. Copy Output to `.env`

```
GOOGLE_CLIENT_ID=<from script output>
GOOGLE_CLIENT_SECRET=<from script output>
GOOGLE_REFRESH_TOKEN=<from script output>
```

### 7. Token Expiry Note

- **External / testing mode**: refresh tokens expire after 7 days
- Options to avoid re-running the script:
  - Publish the app (moves out of testing mode)
  - Use **Internal** consent screen (Google Workspace only)
  - Re-run the setup script when the token expires

---

## Option B: Workload Identity Federation (Google Workspace — Admin Required)

**Requires Google Workspace Super Admin.** Keyless authentication — no JSON key files.

### Part A — Create Service Account (No Key Download)

1. Go to [IAM & Admin → Service Accounts](https://console.cloud.google.com/iam-admin/serviceaccounts)
2. Create a service account named `gworkspace-connector`
3. Note the SA email: `gworkspace-connector@YOUR_PROJECT.iam.gserviceaccount.com`
4. **Do not** create or download a key

### Part B — Create OAuth Client (For OIDC Tokens)

1. Go to [APIs & Services → Credentials](https://console.cloud.google.com/apis/credentials)
2. Create an **OAuth 2.0 Client ID** → **Web application**
3. Note the Client ID and Client Secret
4. Generate a refresh token (e.g., via [OAuth Playground](https://developers.google.com/oauthplayground))
5. Set in `.env`:
   ```
   GOOGLE_OAUTH_CLIENT_ID=<web client ID>
   GOOGLE_OAUTH_CLIENT_SECRET=<web client secret>
   GOOGLE_OAUTH_REFRESH_TOKEN=<refresh token>
   ```

### Part C — Create WIF Pool + OIDC Provider

1. Go to [IAM & Admin → Workload Identity Federation](https://console.cloud.google.com/iam-admin/workload-identity-pools)
2. Create a new pool (e.g., `gworkspace-pool`)
3. Add an **OIDC provider**:
   - Issuer URL: `https://accounts.google.com`
   - **Allowed audiences**: must **exactly match** `GOOGLE_OAUTH_CLIENT_ID` (full string ending `.apps.googleusercontent.com`)
   - Attribute mapping:
     - `google.subject` → `assertion.sub`
     - `attribute.email` → `assertion.email`

### Part D — Grant Service Account Access

1. In the WIF pool → **Grant Access**
2. Select the `gworkspace-connector` service account
3. Recommended: **All identities in the pool** (already scoped by audience)
4. Or filter by `attribute.email` for more restrictive access

### Part E — Download Credential Config

1. In the WIF pool → **Connected Service Accounts** → **Download Config**
2. OIDC ID token path: `/var/run/gworkspace/oidc-token`
3. Source type: **File (file path)**, Format: **Text**
4. The downloaded JSON `credential_source` should reference this path
5. Set `GOOGLE_APPLICATION_CREDENTIALS` to the config file path in `.env`

### Part F — IAM Roles for Domain-Wide Delegation

Grant **Service Account Token Creator** role to:

1. The WIF pool principal (so it can impersonate the SA)
2. The SA itself (so it can sign JWTs for domain-wide delegation)

---

## Domain-Wide Delegation (Both Options, If Using Workspace)

If accessing another user's data in a Google Workspace org:

1. Go to [Google Admin Console → Domain Wide Delegation](https://admin.google.com/ac/owl/domainwidedelegation)
   - Security → Access and data control → API controls → Manage Domain Wide Delegation
2. Add the service account's numeric Client ID
3. OAuth scopes (comma-separated, no spaces):
   ```
   https://www.googleapis.com/auth/gmail.readonly,https://www.googleapis.com/auth/documents.readonly,https://www.googleapis.com/auth/spreadsheets.readonly,https://www.googleapis.com/auth/drive.readonly
   ```
4. **Propagation**: 5 minutes to 24 hours (usually 5-10 min)

---

## Troubleshooting

| Error | Cause | Fix |
|---|---|---|
| `invalid_grant: audience does not match` | WIF OIDC provider audience ≠ `GOOGLE_OAUTH_CLIENT_ID` | Must be character-for-character identical |
| `Permission iam.serviceAccounts.getAccessToken denied` | WIF principal can't impersonate SA | Check Service Account Token Creator role on both pool principal and SA self |
| `unauthorized_client` / `403 Forbidden` | DWD not propagated or wrong scopes | Wait 5-10 min, verify numeric Client ID and scope string in Admin Console |
| `invalid_grant: Token expired or revoked` | Refresh token invalid | Generate new refresh token, update env var |
| `access_denied` | OAuth consent not granted | Check consent screen scopes and test user list |
| `403` on specific API | API not enabled | Enable the API in GCP Console |

---

## Quick Checklist

- [ ] GCP project created
- [ ] All 4 APIs enabled (Gmail, Drive, Docs, Sheets)
- [ ] **If OAuth (Option A):** Desktop OAuth client created, setup script run, `.env` populated
- [ ] **If WIF (Option B):** Service account created (no key), OAuth Web client created
- [ ] **If WIF (Option B):** WIF pool + OIDC provider with correct audience
- [ ] **If WIF (Option B):** SA access granted, credential config downloaded
- [ ] **If WIF (Option B):** Service Account Token Creator roles granted
- [ ] **If Workspace:** Domain-wide delegation configured in Admin Console
- [ ] Agent started: `docker compose up --build -d`
- [ ] Health check passes: `curl http://localhost:8003/health`
- [ ] Test query completes successfully
