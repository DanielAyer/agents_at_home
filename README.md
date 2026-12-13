# Agents-At-Home (AAH)

Local AI agents you talk to by voice, on your own hardware. AAH is the umbrella project: one installer that sets up the pieces and wires them together.

```
Agents-At-Home
├─ Comms trunk   Zenoh router + switchboard-at-home (routes every message)
├─ Voice loop    stt-tts: speech-to-text in, text-to-speech out (Mode: voice, the default)
├─ LLM           default: LangGraph + Ollama, one model serving two requests at a time
└─ simon         the default agent: a simple router ("<agent>, <task>")
```

| Component | Repo | Role |
|---|---|---|
| switchboard-at-home (SaH) | [DanielAyer/switchboard-at-home](https://github.com/DanielAyer/switchboard-at-home) | the hub on the Zenoh trunk; the Android phone app |
| stt-tts | [DanielAyer/stt-tts](https://github.com/DanielAyer/stt-tts) | speech engines (Moonshine by default) |
| sah-agents | [DanielAyer/sah-agents](https://github.com/DanielAyer/sah-agents) | the agents (simon, cal, ...), their sandbox, firewall and resource pool |

The components stay separate repos. AAH uses checkouts that sit next to it (`../switchboard-at-home` and so on), or clones them into `~/.local/share/agents-at-home/src`.

## Install

```bash
sudo apt install dialog git
git clone https://github.com/DanielAyer/agents_at_home && cd agents_at_home
./install.sh
```

The installer asks a few questions in terminal menus, shows a summary, and installs only after you confirm. The install runs in one window with a progress bar and the current step; the full output goes to a log in `~/.local/state/agents-at-home/` (the newest is always `latest.log`; the path is printed when the window closes), and if a step fails the window shows where it stopped and the end of the log:

1. **Install mode**
   - **EIOSM**, Everything Is On The Same Machine: installs every piece fresh, here.
   - **DN**, Distributed Network: points AAH at pieces you already run, on this machine or others.
   - **ADI**, Agent Does It: *coming later*. An agent named ADI surveys your network and picks the right machine for each job.
2. **Your name.** The release phrase is "\<name\> out".
3. **Comms trunk.** "Install Zenoh on this machine" (the default), any Zenoh router found on this machine or the network, or "Manually enter a router address".
4. **Mode.** **Voice loop**: speech in, speech out, through stt-tts. If a switchboard-at-home hub already answers on the chosen trunk, you can use it rather than install another. *Manual Input Mode* (typed text) is coming later.
5. **LLM.**
   - **Install LangGraph + Ollama here** (the default). It picks a model and slot count for your GPU.
   - **An Ollama server you already run**, here or on another machine.
   - **Any OpenAI-compatible server or API** (llama.cpp server, vLLM, LM Studio, OpenAI, …). The API key goes into a file only the agents' service user can read, never into the config.
6. **Database** (DN only). Install PostgreSQL here, or use an existing one.

Before you confirm, it also shows a **resource plan** for this machine:
- **Agent pool:** half of all CPU time, and up to 40% of RAM (24 GB at most).
- **On hybrid CPUs:** agents get the efficiency cores, Ollama half of the performance cores, and you keep the rest.
- **Model:** sized to the GPU's memory. 12 GB or more gets qwen3:8b with two slots.

Re-run with the same answers (they're saved, without the API key):
```bash
./install.sh --answers ~/.config/agents-at-home/answers.env
./install.sh --dry-run            # show every step without running it
```

## After installing

- **Talk:** set the phone app's destination to **simon**, then "cal, what's on tomorrow?"
  - A 2-second pause sends your turn.
  - "computer pause" parks what you're saying so you can talk to someone else; "computer resume" picks it back up.
  - "\<name\> out" releases the agent.
- **Hub:** `aah hub url` prints the link. Open it in your browser on this machine.
- **Health:** `sah-agents check`, or Check in the hub.
- **Logs:** `journalctl -u 'sah-agent@*' -f`, or the hub's Logs tab.

## The hub

A local web page for running AAH: `http://127.0.0.1:7480`, served by `aah-hub.service`. It runs as `aah_user`, the admin account that owns the agents' config, starts and stops with the agents (`sah-agents`, `up`, `down`), and can also run alone with `aah hub`. Your `aah` and `sah-agents` commands act as `aah_user` through sudo, so your other programs, which run as you, can't change the agents.

| Tab | What you do there |
| --- | --- |
| Status | Start all, stop all (the hub stays up), check |
| Agents | Turn agents on and off, set their limits and network, define new ones as a role + tool packs ("Start from Eitri") |
| Settings | Database connections, and every other setting |
| Guide | Edit morals, your guidelines, and the defaults |
| Inbox | Upload CSV and schema files for agents to read |
| Logs | Journal of any unit, or all of them |

When a change needs the services rewritten, an **Apply** bar appears. Apply runs `sah-agents apply`, the root helper your polkit rule allows; it checks every value before writing anything.

**Access.** The hub listens on 127.0.0.1 only. Every API call needs the key in `/var/lib/aah/.config/agents-at-home/hub-key` (mode 600, readable by `aah_user` only), which the link passes to the page after `#`. Other web pages can't send it, and requests for any other host name are refused. LAN access is an fu.

## Development

```bash
python3 -m unittest discover -s tests     # planning, detection, and the installer's menus (scripted dialog)
```

Feature-upgrade todos ("fu") are tracked in [docs/TODO.md](docs/TODO.md).
