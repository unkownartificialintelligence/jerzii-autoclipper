# Jerzii AutoClipper

Turns @Jerzii87.Gaming YouTube streams and Twitch broadcasts into vertical Shorts, on free GitHub Actions, four times a day.

## How posting works

By default (`PUBLISH_MODE=handoff`) AutoClipper does **not** upload to YouTube itself. YouTube locks uploads from an unaudited Google Cloud project to private, so finished Shorts are handed off instead:

1. Each finished Short is attached to this repo's public [shorts-queue release](https://github.com/unkownartificialintelligence/jerzii-autoclipper/releases/tag/shorts-queue).
2. `queue.json` on the [`autoclipper-state` branch](https://github.com/unkownartificialintelligence/jerzii-autoclipper/tree/autoclipper-state) lists each Short's title, caption, transcript and suggested posting time (12:00 and 19:00 New York time, 2 a day).
3. Claude drafts the posts through vidIQ, with @Jerzii87.Gaming connected to vidIQ, and you approve them before anything is posted.

No Google project or Google keys are needed for this mode. Direct scheduled uploads to YouTube are still available as an option, but only after Google approves an API audit (`PUBLISH_MODE=public_scheduled`).

A run turns red when downloads are blocked or a Short can't be delivered, so a green run is not hiding a failure to deliver.

Setup and settings: [autoclipper/SETUP.md](autoclipper/SETUP.md)
