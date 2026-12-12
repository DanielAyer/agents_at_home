# TODO

"fu" means feature-upgrade todo.

## fu: feature upgrades
- [ ] **fu: Internalize the backbone.** AAH runs and manages its own Zenoh router rather than relying on a separately installed `zenohd`.
- [ ] **fu: Voice loop on by default but disableable.** Add a **Comms tab** to pick the stt-tts loop or another input/output schema.
- [ ] **fu: Manual Input Mode.** Typed text in and out, no speech.
- [ ] **fu: ADI ("Agent Does It") install mode.** An LLM agent named ADI examines the network hardware and assigns each job (trunk, speech, model, database) to the right machine.

## Installer
- [ ] Menu for the resource plan (CPU split, memory, model, slots) instead of a read-only summary.
- [ ] Choose which agents to enable at install (simon only today; others depend on your ecosystem and LLM).
- [ ] GPU support beyond NVIDIA (the Ollama sandbox only lets NVIDIA devices through).
- [ ] An uninstall path that undoes everything AAH installed.
