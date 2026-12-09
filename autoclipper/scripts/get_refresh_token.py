"""Run once on your own computer to let the app upload to @Jerzii87.Gaming.

  pip install google-auth-oauthlib
  python scripts/get_refresh_token.py path/to/client_secret.json

A browser opens: sign in with the Google account that owns @Jerzii87.Gaming and pick that
channel. Copy the three printed values into Railway's Variables tab.
"""
import json
import sys

from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.readonly"]

if len(sys.argv) != 2:
    sys.exit(__doc__)

flow = InstalledAppFlow.from_client_secrets_file(sys.argv[1], SCOPES)
creds = flow.run_local_server(port=0, prompt="consent", access_type="offline")
with open(sys.argv[1]) as f:
    raw = json.load(f)
info = raw.get("installed") or raw.get("web")
print("\nGOOGLE_CLIENT_ID=" + info["client_id"])
print("GOOGLE_CLIENT_SECRET=" + info["client_secret"])
print("GOOGLE_REFRESH_TOKEN=" + creds.refresh_token)
