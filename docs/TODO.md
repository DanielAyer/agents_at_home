# TODO

"fu" means feature-upgrade todo.

## fu: feature upgrades
- [ ] **fu: Internalize the backbone.** AAH runs and manages its own Zenoh router rather than relying on a separately installed `zenohd`.
- [ ] **fu: Voice loop on by default but disableable.** Add a **Comms tab** to pick the stt-tts loop or another input/output schema.
- [ ] **fu: Manual Input Mode.** Typed text in and out, no speech.
- [ ] **fu: ADI ("Agent Does It") install mode.** An LLM agent named ADI examines the network hardware and assigns each job (trunk, speech, model, database) to the right machine.

- [ ] **fu: Hub on the LAN.** TLS and a login, so the phone or another machine can open it.
- [ ] **fu: Talk to agents from the hub.** A text box per agent over the trunk (goes with Manual Input Mode).
- [ ] **fu: Hub Comms tab** (see the voice-loop item above).

## Voice
- [x] **Change the vocal schema for the interface.** Release "process" as the end-of-turn keyword. Add spoken commands of the form "computer <command>" that work during dictation, e.g. "computer pause". Done: a 2-second pause sends; "computer pause" / "computer resume" nest contexts (simon keeps its target in step); unknown commands pause and ask; paused contexts drop after 30 min.
- [ ] More "computer" commands as needs come up (e.g. cancel, scratch that).
- [ ] fu: only treat "computer" as a command at the start of a clause, if it trips on everyday speech ("my computer is slow").

## Hub
- [ ] Show each agent's live state on the trunk (registered, busy), not only its service.
- [ ] Edit pack settings and roles with a preview of the full system prompt (`sah-agents guide show <agent>`).

## Installer
- [ ] Menu for the resource plan (CPU split, memory, model, slots) instead of a read-only summary.
- [ ] Choose which agents to enable at install (simon only today; others depend on your ecosystem and LLM).
- [ ] GPU support beyond NVIDIA (the Ollama sandbox only lets NVIDIA devices through).
- [ ] An uninstall path that undoes everything AAH installed.
