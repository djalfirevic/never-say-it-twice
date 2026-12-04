**Their words:**
- Ja bih voleo da ti snimis taj video, posto si mi na drugim projektima to radio i onda si jos dodao neku chill music u pozadini sa nekim tekstom, mozes li to da uradis?

**What I did:**
I checked the tools on their machine for making the demo video. ffmpeg is installed, but it has no text filter (drawtext). Pillow is available for drawing captions and title cards. No terminal recorder is installed. vhs (Homebrew core, needs ttyd) can record a real terminal session from a script. I asked them before installing it. My plan is to record real Claude sessions with only the plugin loaded, add captions drawn with Pillow, and add background music that I generate myself with ffmpeg, so there are no copyright problems.

**Files changed:** .worklog/2026-12-04T111833Z-demo-video-tools.md

**Where it stands:** waiting for them: they need to decide on installing vhs.
