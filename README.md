<p align="center"><img src="docs/hero.svg" alt="Vectron: a small robot with glowing eyes says: This changes nothing between us." width="100%"></p>

<p align="center"><b>A custom Vector robot, built on WirePod.</b><br>
He has a villain's voice and Claude to think with, and he runs from your own Windows PC.</p>

<p align="center"><a href="https://scorecard.dev/viewer/?uri=github.com/vperize/vectron"><img src="https://api.scorecard.dev/projects/github.com/vperize/vectron/badge" alt="OpenSSF Scorecard: how well this repository follows security practices, out of 10"></a></p>

<p align="center">
<a href="#what-he-can-do">What he can do</a> ·
<a href="#how-it-works">How it works</a> ·
<a href="#install-him">Install him</a> ·
<a href="#before-you-trust-him">Before you trust him</a>
</p>

---

## What he can do

| | Ability | Say "Hey Vector", then… |
| :-: | --- | --- |
| 🗣️ | **Talk**, in a calm, metallic villain voice | "why is the sky blue?" |
| 🌦️ | Look up the **web, weather, news and your calendar** | "what does my day look like?" |
| 🛞 | **Drive, turn and look around** | "turn around and tell me what you see" |
| 📝 | **Take notes** and keep your to-do list | "take a note" |
| ⚙️ | **Put Claude to work** on your PC, and report back | "start a job: compare these three phones" |
| 📚 | **Find papers**, and argue about them | "find three papers on sleep and memory" |
| 👁️ | **Read** or **analyze** what you hold up | "what does this say?", "analyze artifact" |
| 🖥️ | **Check your desk**, and give one piece of advice | "check my desk" |
| 🔎 | **Patrol** the house, and remember where things were | "go on patrol", later "where are my keys?" |
| 📋 | Give his **Threat Assessment**: your day, weather, headlines and a new paper | "status report", or by himself once each morning |
| ⏰ | **Remind you** before each event, and say when a job is done | nothing, he does it by himself |
| 🧊 | Use his cube, the **Command Core** | "cube remote on" |
| 🌙 | **Sleep** at night, or right now, and stop snoring after ten minutes | "hibernate", "stay up tonight" |
| ✋ | **Stop it all**. A job on your PC goes on until you say "scrap the job" | "stand down" |

Everything beyond talking is optional. He never leaves his charger for news, and a touch silences him.

**The Command Core:** the side facing up sets his mode.

| Cube | Mode | He speaks up for | One tap |
| --- | --- | --- | --- |
| Upright | Standard, amber | Everything | What is next on your list |
| Face down | Deep focus, crimson | Only what can't wait | How long you have been at it |
| On its side | Rapid capture, violet | Everything | He listens, and saves your words as a note |

Two taps start or end a focus session. After three he listens for a question.

## How it works

<p align="center"><img src="docs/how-it-works.svg" alt="You speak to Vector. WirePod turns it into text. Vectron adds the tools and passes it to Claude. He moves, does the job and says the answer." width="100%"></p>

Vectron runs on your PC, between [WirePod](https://github.com/kercre123/wire-pod) and Claude. It puts nothing on the robot
itself. His built-in commands and habits stay, exploring included.

## Install him

**You need** a Vector 1.0 or 2.0, a Windows 10 or 11 PC with Bluetooth, and
[Python 3.10 or later](https://www.python.org/downloads/).

**1. Connect Vector to WirePod.** Skip this if he already answers through it. Otherwise follow
[WirePod's own guide](https://github.com/kercre123/wire-pod/wiki/Installation). In short:

- Install WirePod on the PC.
- An ordinary Vector needs WirePod's firmware first. On his charger, hold his button for about 15 seconds until his lights come
  back, then open the setup page from the guide in Chrome or Edge and follow it. This can take a couple of hours.
- Clear his user data as the guide shows, then pair him under *Bot Setup* in WirePod.

**2. Get Claude ready.** Install Claude Code in PowerShell, not from npm:

```powershell
irm https://claude.ai/install.ps1 | iex
```

Then make an API key in the [Claude Console](https://platform.claude.com), and save it as the user environment variable
`ANTHROPIC_API_KEY`. You pay for what you use. (Have a Claude plan? See [below](#which-claude-account).)

**3. Install Vectron.** Download this repository, open a new PowerShell window in its folder, and run:

```powershell
powershell -ExecutionPolicy Bypass -File .\setup_vector_bridge.ps1 -Extras on -Voice villain-metal
```

**4. Link the two.** The script ends with three lines. Enter them in WirePod under *Server Settings > Knowledge Graph >
Custom*, and turn on saving chats.

**5. Say "Hey Vector"**, and ask him something.

**To update**, download the newest version and run the script again without options. Your settings stay.
[CHANGELOG.md](CHANGELOG.md) says what is new.

### Switch on more

Run the script again with what you want to add:

| Add | You get |
| --- | --- |
| `-Body on` | Driving, looking around, and gestures with his news |
| `-Return on` | If you ask him to move while he is on his charger, he drives back to it right after he has answered, and says so if he can't. A touch or "stand down" ends that. He doesn't always find it, so stay near him |
| `-Sounds on` | Remarks when he is stroked or picked up |
| `-Skills work,sight,cube,research,alerts,briefing,battery` | Notes and jobs, camera, cube, papers, reminders, Threat Assessment, battery record. Name the ones you want |
| `-Town 'Leeds, UK'`, `-Topics 'stroke, sleep apnoea'` | The weather, and a new paper on up to three topics in turn, in the Threat Assessment |
| `-Calendar` | Asks for a private calendar link he may read |
| `-Sleep 22:00-07:00` | Sleeping hours, and "hibernate". He gives no news then, even if he stays up. Ten minutes after he falls asleep he is muted until he wakes. If the PC goes off meanwhile, he stays silent until it is back |
| `-Voice sidekick` | A quick, warm voice instead of the villain |
| `-Learn off` | He stops learning about you |
| `-Bar off` | No red bar on the screen while a job runs |
| `-Remove` | Removes it all, except your notes, what jobs made, and backups of files they changed |

**Did he go quiet?** With the skill `battery`, `%LOCALAPPDATA%\VectorClaude\battery.log` says when he left his charger, how
his battery was, and what was last seen of him. It only knows what happened while the PC was awake.

<details>
<summary><b>Let him work on a folder, or hear more phrases</b></summary>

Jobs get a copy of the code and text in a folder you name:

```powershell
$v = "$env:LOCALAPPDATA\VectorClaude"
& "$v\venv\Scripts\python.exe" "$v\vector_work.py" folder cohort "C:\path\to\cohort"
```

Use `notes` and a path instead to choose where his notes go. Then run the setup script again.

With the skill `research`, put `vector-run` in front of a command, and he tells you when it has finished.

WirePod answers some phrases itself. `src/wirepod_phrases.py` lets more of them through to Claude. The top of that file says how.

</details>

## Before you trust him

> [!WARNING]
> **WirePod 1.2.18, the newest installer at the time of writing, has a security weakness that this project can't fix.**
> Other devices on your network, and possibly websites you visit, could take control of it, which puts your PC at risk too.
> - Install a [newer WirePod release](https://github.com/kercre123/WirePod/releases) once there is one.
> - Only run it on a home network you trust, and never open its ports to the internet.
> - If your browser asks whether a website may reach devices on your network, say no.
> - Quit WirePod from its menu when you aren't using Vector.

> [!IMPORTANT]
> **Anyone who can talk to him can use whatever you switched on**, such as your calendar, notes and jobs.
> Don't use him for real patient data.

**What leaves your PC**

| What | Goes to |
| --- | --- |
| What people say to him, what he remembers about you, his photos, and whatever he reads out or writes about: your calendar, notes, tasks and job reports | Claude |
| The code and text in a folder you set up for jobs, **including any keys in those files**. For a job about your notes, all of them | Claude |
| The summary a script leaves for `vector-run`, and the titles of recent GitHub changes if you set up a project of your own | Claude |
| The place you ask about, and your town | [Open-Meteo](https://open-meteo.com) |
| Search words for papers, your topics, and the papers named on a page, if you ask for those | Europe PMC |
| Requests for headlines, your calendar, or your own site and its GitHub page, some of them every few minutes | The BBC, or whoever hosts them |
| Downloads while you install | Python's package index and GitHub |

**What protects you**

- The connector only listens on your own PC, needs a key, and refuses requests from web pages.
- Jobs work on a **copy** of your folder, without running programs or using the web. Your files only change when you click.
- In a question where he has read something from outside, such as a web page, he can't drive, start a job, take a note or
  change his memory. He can save the papers he found, and note or work on what he read out before if you then ask for that.
- What he hears stays in memory. Only this goes to disk, in `%LOCALAPPDATA%\VectorClaude` and your notes folder: what you ask
  him to note, remember or work on, a short profile of you that you can read, change or switch off, the words of his latest
  Threat Assessment, for a week which things he saw where, and for two weeks when he was on his charger or lifted off it, if
  you want that record. He keeps no photos.
- He stops at edges and obstacles, and when touched or lifted, as far as his sensors notice. The floor is still the safest
  place for him.

**What doesn't**

- He tries not to keep or search for passwords and talk about patients, but he goes by English patterns and **misses some**,
  bare names above all. Claude has heard it, or seen the photo, by then.
- Reminders and the Threat Assessment say calendar titles **out loud, whoever is in the room**. A title that is only a person's
  name is probably read out.
- Plain photos ("look") aren't checked for private things at all.
- Jobs without a folder can search the web, and save new files among your notes. Read a script before you run it.
- Your connector key, calendar link and GitHub token are plain text in `%LOCALAPPDATA%\VectorClaude`.

**What he isn't**

- **Always right.** Claude makes mistakes. Nothing he says is medical, legal or financial advice, and he isn't a medical device.
- **A security camera or a monitor.** But he does listen and take photos, so tell the people in your home, and ask them before he
  patrols.
- **Free of risk.** You use him at your own. WirePod's firmware may end his warranty, and he can fall or knock something over.
- **Free of charge.** An API key costs money for each question and job. Set a spending limit in the Claude Console.

### Which Claude account

- **An API key** is the default, `-Auth api`.
- **Your own Claude plan** works with `-Auth plan`, after `claude auth login`. It counts towards your plan's limits, and this
  project never sees that sign-in.

Anthropic says that plans are for ordinary, individual use, and that people who build products or services should use API keys.
Check in [Legal and compliance](https://code.claude.com/docs/en/legal-and-compliance) whether a plan suits what you do, and
never use one person's plan to serve others.

## How far it has been tested

| | Real robot | Simulated robot |
| --- | :-: | :-: |
| Talking, voice, driving, notes and jobs | ✅ | ✅ |
| Sleeping hours, muted snoring, news of finished jobs, Threat Assessment, battery record, driving back to his charger | partly | ✅ |
| Camera, patrol, cube, papers, reminders | not yet | ✅ |

GitHub also runs the [tests](tests) on Linux and Windows for every change.

## Change something

The program is in [`src`](src), and the top of each file says what it does. Read [CONTRIBUTING.md](CONTRIBUTING.md) first, and
[docs/SKILLS.md](docs/SKILLS.md) to teach him a new skill. Report security problems as [SECURITY.md](SECURITY.md) says.

## Small print

A hobby project, written with Claude. It isn't made or endorsed by Anthropic, Digital Dream Labs, Anki, WirePod or the BBC, and
their names belong to them. [MIT licence](LICENSE), no warranty. [NOTICE](NOTICE) lists the work of others it uses.

Weather data by [Open-Meteo](https://open-meteo.com), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), free for
non-commercial use only. The headlines belong to the BBC. Papers come from [Europe PMC](https://europepmc.org).
