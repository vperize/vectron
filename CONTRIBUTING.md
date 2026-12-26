# Changing Vectron

## Where things are

| Place | What is there |
| --- | --- |
| `src/` | The program. The setup script copies these files to the PC, all into one folder |
| `tests/` | Tests that need no robot, no WirePod and no Claude |
| `docs/` | The guide for writing skills, and the readme's pictures |
| `CHANGELOG.md` | What is new in each version |
| `setup_vector_bridge.ps1` | Installs, updates and removes everything on Windows |
| `requirements.txt`, `requirements-voice.txt` | The packages, with exact versions and hashes |

## How a change gets in

1. **Start a branch from `main`** for each change, with a short name that says what it is for, such as `fix-bedtime` or
   `add-timer-skill`. Nobody commits to `main` directly.
2. **Commit in small steps**, and push the branch early. Work that is only on one computer can get lost.
3. **Open a draft pull request into `main`.**
4. **Test it.** Run `pip install -r requirements.txt`, then `python -m unittest discover tests`. Add a test for each fault
   you fix. GitHub runs the tests on Linux and Windows too. Say in the pull request what you tried on a real PC and a real
   robot, and what you didn't.
5. **Update the documentation in the same pull request.** What people notice goes in the readme, options also at the top of the
   setup script, and what a skill may use in `docs/SKILLS.md`. Keep it short: say what it does and how to use it, not how
   it works inside. A line in `CHANGELOG.md`, under *Next*, tells them that it is new.
6. **Mark it ready** once the tests pass. After it is merged, delete the branch.

## What never goes in

- Keys, tokens, calendar links and passwords
- Names, email addresses, home folders, serial numbers, network addresses, and anything about patients. Tests use made-up examples
- What the program saves while it runs, such as `bridge_config.json`, `memory.json`, notes and logs
- Voices, names, lines or pictures that copy a real person or a film
- Your own notes and settings for AI coding tools, such as `CLAUDE.md`. `.gitignore` leaves them out

## What makes a change useful to others

- It works in other homes: personal choices, places and names are settings, not code
- What not everyone wants is an option, or a skill of its own that can stay off
- What it sends out of the PC, costs or risks is in the readme

## Before you change the code

- Keep `from_here()` in `src/vector_claude_bridge.py`. It refuses what a web page sends.
- [docs/SKILLS.md](docs/SKILLS.md) lists the rules that keep the robot safe and his owner's words private.
- The readme says what is protected and what isn't. If a change alters that, change the readme too.
