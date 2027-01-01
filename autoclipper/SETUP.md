# Jerzii AutoClipper on GitHub Actions (free)

Sources: **YouTube** (@Jerzii87.Gaming) and **Twitch** (past broadcasts + the clips your viewers make).

Four times a day, GitHub checks @Jerzii87.Gaming for new GTA 6 streams or videos. When it finds one, it:

1. Downloads the VOD.
2. Scores every moment by loudness spikes, action and reaction words, and skips moments that look like cutscenes.
3. Has Claude pick the best 6 moments and write each one's title, description, tags, hook and TikTok/Reels caption from your vidIQ keyword list.
4. Renders vertical Shorts with a hook line and bold captions.
5. Queues them for posting at 12:00 and 19:00 New York time, 2 a day, with no repeats.

**Twitch:** every run also checks your Twitch channel:
- **Past broadcasts** get clipped the same way as YouTube streams, once the stream has been over for 30 minutes.
- **Viewer clips:** the most-viewed clip your viewers made that week becomes its own Short, kept whole because a viewer already picked the moment. That's 1 per run, and only clips with 5 or more views.
- **Same stream on both:** if you simulcast to YouTube and Twitch, the stream is clipped only once.
- **Twitch plug:** every Short's description gets a "Live on Twitch" link to grow your Twitch from your Shorts.
- **Turn on "Store past broadcasts"** in the Twitch Creator Dashboard (Settings > Stream) before you go live, or Twitch saves nothing. Twitch deletes past broadcasts after 7 days (14 for Affiliates, 60 for Partners and Prime or Turbo users), so the 4-a-day schedule gets to them well before then. Highlights don't expire, and old ones feed backlog mode.

**Backlog mode:** when you haven't streamed anything new, it clips one of your older streams per run, so there's always something posting. It picks GTA streams first, then the streams with the most views. It never clips the same stream twice. It stops pulling old streams once about 4 days of Shorts are queued, so your schedule never fills up weeks ahead. Older footage from other games (Red Dead, Fortnite...) gets titles and tags for that game, never mislabeled as GTA 6.

Runs with nothing new and a full queue end after about a minute. The queue is saved on the `autoclipper-state` branch.

## Where to run it: minutes matter
- **Public repo: unlimited free minutes (recommended).** Put this in its own public repo. Your keys stay private in encrypted Secrets, and only the code is visible.
- **Private repo: 2,000 free minutes a month.** In Jerzii-Server, the Hashrate Desk workflow already runs every 30 minutes and uses most of that. Clipping long streams could push you past the free minutes. Check Settings > Billing > Usage.

## How posting works
The default mode, `handoff`, needs no Google project and no keys:

1. Each finished Short goes on this repo's **shorts-queue** release, and `queue.json` on the `autoclipper-state` branch lists its title, caption, transcript and posting time. Both are public, like the rest of this repo.
2. Claude drafts the posts through vidIQ, with **@Jerzii87.Gaming connected to vidIQ**, and you approve them.

Without an `ANTHROPIC_API_KEY`, moments are picked by sound, action and reaction words only, and titles are placeholders marked `needs_title` for Claude to rewrite from the transcript.

At most 7 days are queued (`QUEUE_MAX_DAYS`), 2 streams are cut per run (`MAX_SOURCES_PER_RUN`), and the newest streams go first. A run turns red when downloads are blocked or a Short can't be delivered.

## Post without vidIQ (works from a phone)
Your own Google login uploads approved Shorts straight to YouTube, with no vidIQ daily limit.

Google's revision history now says uploads from unverified projects are no longer forced private, which reverses its 2020 rule. The first direct post is the proof: check that it goes public on time. YouTube still has its own daily upload limits.

1. **Project:** at console.cloud.google.com create a project called "Jerzii AutoClipper", then enable **YouTube Data API v3**.
2. **Consent screen:** under Google Auth Platform choose **External**, add your email, then **Publish app**. Left in testing, the login expires after 7 days.
3. **Client:** Clients > Create client > **Web application**. Under "Authorized redirect URIs" add `https://developers.google.com/oauthplayground`. Keep the client ID and secret it shows.
4. **Login code:** open developers.google.com/oauthplayground, tap the gear, tick **Use your own OAuth credentials** and paste the ID and secret. In step 1 enter these two scopes, separated by a space, and authorize:
   `https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly`
   Pick **@Jerzii87.Gaming**. Google warns that the app is unverified because it's your own: Advanced > continue. Then tap **Exchange authorization code for tokens** and copy the **refresh token**.
5. **Secrets:** in this repo, Settings > Secrets and variables > Actions, add `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` and `GOOGLE_REFRESH_TOKEN`. Never paste them in a chat, an issue or a file.
6. **Test:** Actions > **Post a Short** > Run workflow. It signs in and uploads nothing.

Each approved Short is pushed on its own `outbox/...` branch with `outbox/post.json` and the video. The workflow uploads it private with its release time, checks YouTube kept that time, and deletes the branch. A failed post keeps its branch. If the log already shows a YouTube link, don't run it again, or the Short uploads twice.

## Optional setup: direct uploads with your own Google project
Only needed if you want uploads without vidIQ. Skip steps 3 and 6 otherwise.


### 1. Channel ID
Already filled in: `UCj5ttyRdIcZTvoFxqi8IL3w` (@jerzii87.gaming). To use another channel, add a Variable `YT_CHANNEL_ID`.

### 2. Claude API key
Go to console.anthropic.com > API Keys > Create key.

### 3. Google upload access
1. Go to console.cloud.google.com and create a project called "Jerzii AutoClipper".
2. Enable **YouTube Data API v3**.
3. Set up the OAuth consent screen: choose External, add your email as a test user, then **Publish app** so the token doesn't expire after 7 days.
4. Go to Credentials > OAuth client ID > **Desktop app** and download the JSON file.
5. On your computer, run:
   ```
   pip install google-auth-oauthlib
   python autoclipper/scripts/get_refresh_token.py client_secret.json
   ```
   Sign in with the account that owns **@Jerzii87.Gaming** and pick that channel.

### 4. Twitch
On the Variables tab (next step's page), add `TWITCH_CHANNEL` = your Twitch name (for example `jerzii87`). No Twitch password or key is needed for public broadcasts and clips. Subscriber-only broadcasts need cookies (see "If downloads fail"; export cookies for twitch.tv too).

### 5. Add the Secrets in GitHub
Go to Repo > Settings > Secrets and variables > Actions > **New repository secret** and add:

| Secret | Value |
|---|---|
| `ANTHROPIC_API_KEY` | from step 2 |
| `GOOGLE_CLIENT_ID` | printed in step 3 |
| `GOOGLE_CLIENT_SECRET` | printed in step 3 |
| `GOOGLE_REFRESH_TOKEN` | printed in step 3 |
| `YTDLP_COOKIES` | optional; see "If downloads fail" |

Optional **Variables** (same page, Variables tab): `PUBLISH_MODE`, `POST_SLOTS` (e.g. `12:00,19:00,21:00`), `CLIPS_PER_SOURCE`, `WHISPER_MODEL`, `SKIP_LETTERBOX`, plus these backlog settings:

| Variable | Default | What it does |
|---|---|---|
| `BACKLOG_ENABLED` | `true` | `false` turns off clipping old streams |
| `BACKLOG_TITLE_FILTER` | (all games) | e.g. `gta,red dead` to only use old streams of those games |
| `BACKLOG_QUEUE_DAYS` | `4` | how many days of posts to keep queued before it stops pulling old streams |
| `BACKLOG_MIN_MINUTES` | `10` | skips older videos shorter than this |
| `TWITCH_CHANNEL` | (off) | your Twitch name; turns Twitch on |
| `TWITCH_TITLE_FILTER` | (all streams) | e.g. `gta` to only clip Twitch streams with GTA in the title |
| `TWITCH_USE_CLIPS` | `true` | turn viewer clips into Shorts |
| `TWITCH_CLIPS_PER_RUN` | `1` | viewer clips used per run (4 runs a day) |
| `TWITCH_CLIP_MIN_VIEWS` | `5` | ignore clips with fewer views |
| `TWITCH_PLUG` | `true` | add your Twitch link to every Short |
| `SIMULCAST_DEDUPE` | `true` | treat YouTube and Twitch streams that started within 3 hours of each other as the same stream |
| `SOURCE_MAX_HEIGHT` | `720` | download resolution; long VODs at 1080p can fill the free runner's disk |

### 6. Turn on public auto-posting
If the first direct post stays private, your project still needs the audit. Apply with the "YouTube API Services – Audit and Quota Extension Form" and describe it as: "Personal tool uploading Shorts clipped from my own livestreams to my own channel."

This mode posts everything the GitHub run makes, with no approval step. To use it, add the Google secrets and set the Variable `PUBLISH_MODE` = `public_scheduled`.

## Using it
- **Run now or clip a specific video:** Actions tab > AutoClipper > **Run workflow**, then paste a video ID.
- **Long-video package** (titles, description, tags, thumbnail brief, voiceover script): Run workflow and enter a calendar day (1–30). It shows in the run's summary and is saved in `packages/` on the `autoclipper-state` branch.
- **TikTok / Reels:** every run with new Shorts has a `shorts-N` download at the bottom of the run page (kept 3 days), and the captions are in the run summary.
- **What got posted:** each run's summary lists every Short with its YouTube link and the time it goes public.

## If downloads fail
YouTube (and sometimes Twitch) can block downloads from cloud machines ("Sign in to confirm you're not a bot"). If that happens:
1. Export youtube.com (and twitch.tv) cookies while signed in, using a "Get cookies.txt" browser extension.
2. Paste the whole file into a secret named `YTDLP_COOKIES`.

Cookies let anyone holding them use that Google account, so use a spare account, not your main one. Until the secret is set, scheduled YouTube runs wait instead of failing.

### Clipping without cookies
A daily Claude task imports streams under about 80 minutes through vidIQ (299 MB limit, 360p) and cuts them with:

```
python -m app.cli scan --file stream.mp4
python -m app.cli cut --file stream.mp4 --out short.mp4 --start 555 --end 590 --hook "This getaway car is falling apart"
```

Drafts are posted only after you approve them.

## Ground rules it follows
- It only clips **your own** channel's videos.
- It doesn't post cutscene-only clips, endings or spoilers.
- It avoids graphic-violence titles.

Spot-check the first week's Shorts anyway.
