<div align="center">

<h1>
<img src="docs/images/logo.svg" alt="Listlark" width="420">
</h1>

### Job hunting is a second job. Listlark does the boring half.

For anyone looking for a job at a tech company or a startup, whatever the role.<br>
It collects new openings from thousands of company job boards, shows you which ones fit and why,<br>
and keeps every application on track. It runs on your own computer: no account, no cloud, no tracking.

<a href="https://github.com/dirualv/listlark/releases/latest/download/Listlark-macOS.dmg"><img src="https://img.shields.io/badge/Download_for-macOS-286ebc?style=for-the-badge&logo=apple&logoColor=white" alt="Download for macOS"></a>
<a href="https://github.com/dirualv/listlark/releases/latest/download/Listlark-Windows.exe"><img src="https://img.shields.io/badge/Download_for-Windows-286ebc?style=for-the-badge" alt="Download for Windows"></a>
<a href="https://github.com/dirualv/listlark/releases/latest/download/Listlark-Linux.tar.gz"><img src="https://img.shields.io/badge/Download_for-Linux-286ebc?style=for-the-badge&logo=linux&logoColor=white" alt="Download for Linux"></a>

**First time installing something like this? [The download page](https://dirualv.github.io/listlark/) shows each step.**

<a href="#quick-start"><img src="https://img.shields.io/badge/runs_on-your_own_computer-286ebc" alt="Runs on your own computer"></a>
<a href="#features"><img src="https://img.shields.io/badge/speaks-English_%C2%B7_Deutsch_%C2%B7_Espa%C3%B1ol-286ebc" alt="In English, German and Spanish"></a>
<a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-286ebc" alt="MIT license"></a>

[Quick start](#quick-start) · [Features](#features) · [Your data](#your-data) · [Costs](#costs) · [AI engines](#ai-engines) · [Good to know](#good-to-know)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/summary-dark.webp">
  <img src="docs/images/summary-light.webp" alt="The Summary page: weekly goal, interview rate, jobs to review with their fit, the job sites to open, the latest applications and a calendar of activity">
</picture>

<sub>The person, companies, jobs and numbers in these screenshots are invented.</sub>

</div>

## Quick start

Download it, open it, and that's all: there's nothing else to install.

| On | Get | Then |
|---|---|---|
| **macOS** 11 or newer | [Listlark-macOS.dmg](https://github.com/dirualv/listlark/releases/latest/download/Listlark-macOS.dmg) | Open it, and drag Listlark to Applications |
| **Windows** 10 or 11 | [Listlark-Windows.exe](https://github.com/dirualv/listlark/releases/latest/download/Listlark-Windows.exe) | Run it. It doesn't need an administrator |
| **Linux** (x86-64) | [Listlark-Linux.tar.gz](https://github.com/dirualv/listlark/releases/latest/download/Listlark-Linux.tar.gz) | Unpack it and run `./Listlark/listlark`, which adds it to your applications menu |

A short guide asks what you're looking for. At the end, press **Find jobs now**. It can take around ten minutes, and you can keep using Listlark in the meantime.

> [!IMPORTANT]
> **The first time, your computer will warn you.** Listlark isn't signed with a paid developer certificate, so macOS and Windows can't tell who made it. To open it anyway:
>
> - **macOS**: close the warning, open System Settings › Privacy & Security, scroll down, press **Open Anyway** next to Listlark and type your password.
> - **Windows**: press **More info**, then **Run anyway**.
>
> The [download page](https://dirualv.github.io/listlark/) shows these steps with pictures, in English, German and Spanish. Only do this with a file you downloaded from there or from here. If you'd rather not, [run it from the code](#run-it-from-the-code).

Listlark opens in a window of its own if you have Chrome, Edge, Brave, Vivaldi or Chromium. Otherwise it opens in a tab of your usual browser.

Closing the window doesn't stop it: it keeps running in the background until you log out. In **Settings › General** you can quit it, or have it **start with your computer** so it finds new jobs without you opening it. To update, download the new version and open it; your data stays where it is.

### Run it from the code

This way you need [Python 3.11 or newer](https://www.python.org/downloads/), and nothing else: there are no packages to install, nothing to build and no database to set up.

```bash
git clone https://github.com/dirualv/listlark.git
cd listlark
```

Then double-click `Listlark.command` on macOS or `Listlark.bat` on Windows, or run `./listlark.sh` on Linux. Your browser opens at `http://127.0.0.1:8765`.

The first time, the launcher asks whether Listlark should **start by itself** from then on, without a terminal window. Say yes and you never need the launcher again.

You can also give that page its own icon and window: install it from Chrome or Edge (the install icon in the address bar) or from Safari (File › Add to Dock).

## Features

### One list instead of ten tabs

Thousands of companies, many of them tech companies and startups, publish their openings on Ashby, Greenhouse and Recruitee. Listlark reads those boards directly, so it finds jobs that search engines haven't picked up yet. It's free and needs no account.

Those companies don't only hire engineers: there are jobs in product, design, sales, marketing, finance and HR too.

You can add Google, LinkedIn's public search, and the job-alert emails you get from LinkedIn, Wellfound and Joppy. A job posted in several places shows up once.

Then go through the day's jobs without touching the mouse:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/keyboard-dark.gif">
  <img src="docs/images/keyboard-light.gif" alt="Going through a list of jobs with the keyboard: J moves down, Enter shows why a job fits, X dismisses it, Z undoes that and A marks it as applied">
</picture>

### Know why a job fits before you open it

Turn on AI and every job gets a fit score that explains itself: skills, role, seniority and industry, with pros and cons in plain words. If you're missing something the job requires, the score can't go above 35%.

You also get:

- **What the company is like to work for**, from 0 to 10, with links to the sources.
- **An estimated salary** when the posting doesn't give one. It's marked with ≈ and shows where it comes from.
- **Up to ten criteria of your own**, written the way you'd say them: "good work–life balance", "little on-call", "they hire in Portugal".

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/why-dark.webp">
  <img src="docs/images/why-light.webp" alt="A job opened in the list: why it is a 96% fit, what the company is like, the estimated salary and where it is posted">
</picture>

AI is optional and stays off until you choose an engine. Without it, Listlark still finds, filters and tracks jobs.

### Never lose track of an application

Mark a job as applied, or paste a job link, and Listlark keeps the company, role, salary and date. It shows how long you've been waiting, tells you when it's time to follow up, and adds interviews to your calendar.

With AI on, you can also connect your mailbox (Outlook.com and Proton Mail can't be read). Interview invitations, cancellations and rejections then update your applications by themselves, and you can undo any change.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/applications-dark.webp">
  <img src="docs/images/applications-light.webp" alt="The Applications page: each one with its status, days waiting, next step, location, salary and date">
</picture>

### See what's working

Interview rate, reply rate, time to reply, a weekly goal, a funnel, and which sources get you answers.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/stats-dark.webp">
  <img src="docs/images/stats-light.webp" alt="The Stats page: interview and reply rates, applications by week, the funnel, a calendar of activity and results by source">
</picture>

### And also

- **It syncs by itself** up to four times a day. With AI from a subscription or on your own computer, it also tells you when a good match arrives (on macOS and Linux). If you let Listlark start by itself, it syncs in the background; if not, while Listlark is open.
- **English, German and Spanish**, in light and dark.
- **Filters for what you won't take**: country, cities, remote, age, minimum salary, and companies you don't want to see again.
- **A Summary you can rearrange**, so the first screen shows what matters to you.
- **One export file** with your applications, roles and details, for a backup or a new computer.

<details>
<summary><b>Keyboard shortcuts</b></summary>
<br>

| Anywhere | | In Jobs | |
|---|---|---|---|
| <kbd>1</kbd> – <kbd>4</kbd> | Switch tabs | <kbd>J</kbd> <kbd>K</kbd> | Move down and up |
| <kbd>/</kbd> | Search | <kbd>Enter</kbd> | See why it fits |
| <kbd>N</kbd> | New application | <kbd>O</kbd> | Open the posting |
| <kbd>Z</kbd> | Undo | <kbd>V</kbd> | Mark as seen |
| <kbd>M</kbd> | My details | <kbd>G</kbd> | Save for later |
| <kbd>,</kbd> | Settings | <kbd>A</kbd> | Mark as applied |
| <kbd>?</kbd> | Show the shortcuts | <kbd>X</kbd> | Dismiss |
| | | <kbd>Shift</kbd> <kbd>X</kbd> | Hide that company |
| | | <kbd>S</kbd> | Sync |

</details>

## Your data

Your applications, notes, CV and settings live in a folder of your user account (`python3 -m listlark paths` tells you where). Listlark has no servers of its own, so there's nothing to sign up for and it collects nothing about you.

This is what does go out, and when:

| What | Where it goes | When |
|---|---|---|
| Requests for jobs and company logos | The job sites, the companies' own sites, and [Common Crawl](https://commoncrawl.org) for the list of companies | When you sync, paste a job link or open the page |
| Your roles and places | [Apify](https://apify.com), which runs the searches | If you turn on Google or LinkedIn |
| Your CV, your profile and the jobs | The AI engine you choose | If you turn on AI |
| Emails that name a company you've applied to | The same AI engine | If you let it read replies. Your mailbox is never changed |

With an AI model that runs on your computer, your CV and your emails never leave it.

## Costs

| What | What it costs |
|---|---|
| **Listlark** | Free and open source |
| **Company job boards and alert emails** | Free |
| **Google and LinkedIn searches** | Apify's free plan covers about 40 syncs a month, with no card |
| **AI with a Claude or ChatGPT subscription** | Nothing extra: it uses your plan's limits |
| **AI with an API key** | Pay per use. You see an estimate first, and every batch has a limit: in dollars if the model's price is known, otherwise in number of jobs |
| **AI on your own computer** | Free |

With an API key, the estimate and the limit are for scoring jobs. Writing your profile, suggesting searches and reading employers' replies are paid without them. Replies are read at every sync if you turn them on, up to 20 emails each time.

## AI engines

| Engine | Fit, your criteria, CV summary, replies | Company reputation, salary estimates |
|---|:---:|:---:|
| **Claude Code**, with a Claude subscription | ✓ | ✓ |
| **Codex**, with a ChatGPT subscription | ✓ | ✓ |
| **Anthropic API** | ✓ | ✓ |
| **OpenAI API**, Gemini, OpenRouter and other compatible services | ✓ | |
| **Ollama** or **LM Studio**, on your computer | ✓ | |

The last column needs an engine that can search the web.

## Good to know

- **It's young.** This is version 0.1.0, built and used on macOS. The downloads for Windows and Linux are tried automatically on GitHub's computers, but nobody has used them at home yet. If you try one, please [say how it went](https://github.com/dirualv/listlark/issues).
- **It isn't the best fit for every field.** The free sources bring very little from law firms, schools or the public sector. For those, LinkedIn's search or its alert emails may bring more, and you can still track any application by hand.
- **It doesn't apply for you.** It finds, sorts and reminds. The applications are yours.
- **AI gets things wrong.** Use the scores to decide what to read first, and read the posting before ruling a job out.
- **Google and LinkedIn are off by default.** Those searches run through third-party tools on Apify, so check that you're comfortable with those sites' terms before turning them on. LinkedIn's public search also differs from what you see when you're signed in.
- **There's no password.** The page only answers on your own computer, but anyone using that computer can open it.

## Development

The server uses only Python's standard library, and the page is plain JavaScript with no build step. To change something, read [how to contribute](CONTRIBUTING.md) first. Security problems are [reported in private](SECURITY.md).

```
listlark/   the server: job sources, sync, AI, mail and schedule
web/        the page, with its languages in web/js/i18n
packaging/  what makes the downloads for macOS, Windows and Linux
site/       the download page, https://dirualv.github.io/listlark/
tests/      the server's tests, and the page's in tests/js
```

Run the tests (the second command needs [Node.js](https://nodejs.org) 22.7 or newer):

```bash
python3 -m unittest discover -s tests -t .
node --test tests/js/
```

To try a change without touching your own data, use another folder and another port:

```bash
python3 -m listlark --data-dir ~/listlark-test --port 8766
```

<details>
<summary><b>Commands and optional packages</b></summary>
<br>

| Command | What it does |
|---|---|
| `python3 -m listlark` | Start Listlark |
| `python3 -m listlark open` | Start it in the background if it isn't running, and show its window (what the downloads do) |
| `python3 -m listlark check` | Say whether it can run here, and what to do if it can't |
| `python3 -m listlark paths` | Show where your settings, data and logs are |
| `python3 -m listlark service install` | Start it by itself from now on, without a window. Run it again after updating Listlark |
| `python3 -m listlark service uninstall` | Stop doing that. Your data stays |
| `python3 -m listlark service status` | Say whether it starts by itself |

On Windows, write `py` instead of `python3`. Starting by itself works on macOS, on Linux with systemd, and on Windows with the Python from python.org (the one from the Microsoft Store can't do it).

Two packages are optional: `pypdf`, to read a CV in PDF on your computer (the downloads have it), and `anthropic`, to use the Anthropic API. The page and `python3 -m listlark check` give you the command to install each one.

To make the download for the system you're on, run `python3 packaging/build.py` (on Windows it needs [Inno Setup 6](https://jrsoftware.org/isinfo.php)). A tag such as `v0.1.0` makes the three of them on GitHub, tries them and leaves them in a draft release.

</details>

## License

[MIT](LICENSE). Listlark isn't affiliated with LinkedIn, Google, Apify, Anthropic, OpenAI or any other company named here.
