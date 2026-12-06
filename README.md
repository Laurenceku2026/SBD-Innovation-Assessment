# Stanley Black & Decker Innovation Assessment

Independent Streamlit app (not TechLife SSO). Assessment, Word, and Excel match Innovation Analysis.

## Login

- UI defaults to **English**. Stale Chinese session / `?lang=zh` prefs are reset once on upgrade; 中文 still works via the language button. Top right: 中文 / English / ⚙️ admin (`Laurence_ku`).
- Gate UX (SharePoint-like, Streamlit-feasible):
  - Returning approved users with a saved browser session (signed JWT, ~30 days) enter the app with **no form**.
  - New visitors enter work email first: approved → password step; unknown → apply-for-access box; pending/disabled get a clear status.
  - Email alone never grants access (password or remember-token required).
- Apply with email → admin approves.
- Initial password: `1234567`. Users change it after login.
- VOC web search prioritizes US consumer media (Reddit, YouTube, Amazon) when United States is selected.

### Microsoft / Entra SSO (optional, not wired)

True SharePoint/Entra single sign-on needs an Azure AD app registration (tenant ID, client ID, client secret), a redirect URI to this Streamlit Cloud URL, and those values in Streamlit Cloud secrets. That is not configured here; the remember-token + email-first gate is the secure Streamlit-native path.

## Setup

1. In the existing TechLife Supabase SQL editor, run `sql/sbd_schema.sql`. If tables already exist, also run `sql/sbd_migration_logo.sql` so admin can save a company logo.
2. Create a GitHub repo, push this folder, deploy on Streamlit Cloud with `app.py`.
3. Paste `secrets.example.toml` values into Streamlit Cloud secrets (use the **service role** key).
4. Open ⚙️, sign in as admin, set admin emails, approve requests or add users.

TechLife portal is unchanged.
