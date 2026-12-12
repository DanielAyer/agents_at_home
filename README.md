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
sudo apt install whiptail git
git clone https://github.com/DanielAyer/agents-at-home && cd agents-at-home
./install.sh
```

The installer asks a few questions in terminal menus, shows a summary, and installs only after you confirm:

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

- **Talk:** set the phone app's destination to **simon**, then "cal, what's on tomorrow, process."
  - "process" sends your turn.
  - "\<name\> out" releases the agent.
- **Add an agent:** `sah-agents config add service.agents <name>`, then re-run sah-agents' `./install.sh --service`.
- **Health:** `sah-agents check`.
- **Logs:** `journalctl -u 'sah-agent@*' -f`.

## Development

```bash
python3 -m unittest discover -s tests     # planning, detection, and the installer's menus (scripted whiptail)
```

Feature-upgrade todos ("fu") are tracked in [docs/TODO.md](docs/TODO.md).
