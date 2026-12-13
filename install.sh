#!/usr/bin/env bash
# Agents-At-Home (AAH) installer.
#
#   ./install.sh                  ask (dialog menus), then install in one progress window (log in ~/.local/state/agents-at-home)
#   ./install.sh --ask-only       ask and save the answers; install nothing
#   ./install.sh --answers FILE   install from saved answers, no questions
#   ./install.sh --dry-run        show every step instead of running it
#   ./install.sh --hub            only (re)install the hub, on a machine where sah-agents runs
#
# Answers are saved to ~/.config/agents-at-home/answers.env, so a re-run can
# reuse them:  ./install.sh --answers ~/.config/agents-at-home/answers.env
#
# Install modes:
#   EIOSM  Everything Is On The Same Machine: install every piece fresh, here.
#   DN     Distributed Network: point AAH at pieces you already run, here or on
#          other machines (Zenoh router, switchboard-at-home, an LLM server, Postgres).
#   ADI    Agent Does It: an agent named ADI surveys your network and picks the
#          right machine for each job. (fu: not built yet.)
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AAH_HOME="${AAH_HOME:-$HOME/.local/opt/agents-at-home}"
CONF_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/agents-at-home"
ANSWERS="$CONF_DIR/answers.env"
SRC="${AAH_SRC:-$HOME/.local/share/agents-at-home/src}"
GITHUB="${AAH_GITHUB:-https://github.com/DanielAyer}"
WT="${AAH_DIALOG:-${AAH_WHIPTAIL:-dialog}}"      # dialog (whiptail works too)
LOG_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/agents-at-home"
DB_PW=""                                        # asked before the install; never saved
TITLE="Agents-At-Home"
DRY=0
ASK=1
ASK_ONLY=0
HUB_ONLY=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --dry-run)  DRY=1 ;;
    --ask-only) ASK_ONLY=1 ;;
    --hub)      HUB_ONLY=1 ;;
    --answers)  ASK=0; ANSWERS="$2"; shift ;;
    -h|--help)  sed -n '2,18p' "$0"; exit 0 ;;
    *) echo "unknown option: $1 (see --help)"; exit 2 ;;
  esac
  shift
done

PROGRESS_FD="" PROGRESS_TOTAL=1 PROGRESS_STATE="" PROGRESS_STEP=0
say()  {
  printf '\n== %s\n' "$*"
  if [[ -n "$PROGRESS_FD" ]]; then
    PROGRESS_STEP=$(( PROGRESS_STEP + 1 ))
    (( PROGRESS_STEP <= PROGRESS_TOTAL )) || PROGRESS_TOTAL=$PROGRESS_STEP   # a step the plan didn't show
    local pct=$(( (PROGRESS_STEP - 1) * 100 / PROGRESS_TOTAL ))
    printf 'XXX\n%d\nStep %d of %d\n\n%s\nXXX\n' "$pct" "$PROGRESS_STEP" "$PROGRESS_TOTAL" "$*" >&"$PROGRESS_FD"
    printf '%s\n' "$*" > "$PROGRESS_STATE"
  fi
}
run()  { if (( DRY )); then printf '+ %s\n' "$*"; else "$@"; fi; }
run_sh() { if (( DRY )); then printf '+ %s\n' "$1"; else bash -c "$1"; fi; }
die()  { echo "STOPPED: $*" >&2; exit 1; }

# --- the screen: dialog boxes on one steady screen (answers go to stdout) -------------------
# dialog normally switches the terminal to its alternate screen and back for every box, which
# makes each box blink in and out. A copy of your terminal's description without those two
# codes (smcup/rmcup), used for dialog only, keeps every box on one screen.
DLG_ENV=()
steady_screen() {
  [[ "$(basename "$WT")" == dialog && -n "${TERM:-}" && "$TERM" != dumb ]] || return 0
  command -v infocmp >/dev/null 2>&1 && command -v tic >/dev/null 2>&1 || return 0
  local dir="$AAH_HOME/terminfo" name="aah-$TERM"
  if ! TERMINFO="$dir" infocmp "$name" >/dev/null 2>&1; then
    mkdir -p "$dir"
    infocmp -x "$TERM" 2>/dev/null \
      | sed -E -e 's/(smcup|rmcup)=[^,]*,//g' -e "1,/^[^#]/ s/^[^#|][^|,]*/$name/" \
      | tic -x -o "$dir" - 2>/dev/null || return 0
  fi
  DLG_ENV=(env TERMINFO="$dir" TERM="$name")
}
dlg() { "${DLG_ENV[@]}" "$WT" --backtitle "$TITLE installer" --title "$TITLE" "$@"; }
wt_menu() {    # wt_menu TEXT DEFAULT tag desc [tag desc ...]
  local text="$1" def="$2"; shift 2
  local n=$(( $# / 2 ))
  dlg --default-item "$def" --menu "$text" 20 78 "$n" "$@" 3>&1 1>&2 2>&3
}
wt_input()    { dlg --inputbox "$1" 10 78 "$2" 3>&1 1>&2 2>&3; }
wt_password() { dlg --insecure --passwordbox "$1" 10 78 3>&1 1>&2 2>&3; }
wt_msg()      { dlg --msgbox "$1" 14 78; }
wt_yesno()    { dlg --yesno "$1" 22 78; }
need_dialog() {
  command -v "$WT" >/dev/null 2>&1 && return 0
  if [[ "$WT" == dialog ]]; then
    echo "Installing dialog (the installer's menus)"
    sudo apt-get install -y dialog >/dev/null && return 0
    command -v whiptail >/dev/null 2>&1 && { WT=whiptail; return 0; }
  fi
  die "needs dialog:  sudo apt install dialog"
}

# --- Python for the helpers (detection, planning) -----------------------------------------
pick_python() {
  for c in python3 python3.13 python3.12 python3.11; do
    if command -v "$c" >/dev/null 2>&1 &&
       "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
      echo "$c"; return 0
    fi
  done
  return 1
}
bootstrap() {
  if [[ -n "${AAH_PY:-}" ]]; then PY="$AAH_PY"; return; fi
  local sys_py
  sys_py="$(pick_python)" || die "needs Python 3.11 or newer (sudo apt install python3 python3-venv)"
  if [[ ! -x "$AAH_HOME/venv/bin/python" ]]; then
    echo "Setting up the installer's helper environment in $AAH_HOME"
    mkdir -p "$AAH_HOME"
    "$sys_py" -m venv "$AAH_HOME/venv" || die "python venv failed: sudo apt install python3-venv"
    "$AAH_HOME/venv/bin/python" -m pip install --quiet --upgrade pip "eclipse-zenoh>=1.10,<2"
  fi
  PY="$AAH_HOME/venv/bin/python"
}
aah() { PYTHONPATH="$HERE" "$PY" -m aah "$@"; }

# --- the questions --------------------------------------------------------------------------
ask() {
  eval "$(aah plan)"

  # 1. Install mode
  while true; do
    MODE="$(wt_menu "How should Agents-At-Home be installed?" EIOSM \
      EIOSM "Everything Is On The Same Machine: install it all here, fresh" \
      DN    "Distributed Network: use pieces you already run, here or elsewhere" \
      ADI   "Agent Does It: ADI surveys your network and decides (coming later)")"
    [[ "$MODE" != ADI ]] && break
    wt_msg "ADI isn't built yet (it's on the feature-upgrade list).\n\nChoose EIOSM or DN for now."
  done

  # 2. Your name
  NAME="$(wt_input "Your name. To release an agent you'll say \"<name> out\"." "${NAME:-}")"
  [[ -z "$NAME" ]] && NAME="user"

  # 3. Comms trunk (Zenoh)
  local found=() items=() def="install"
  mapfile -t found < <(if [[ -n "${AAH_FAKE_ROUTERS:-}" ]]; then tr ' ' '\n' <<<"$AAH_FAKE_ROUTERS";
                       else aah routers; fi)
  for r in "${found[@]}"; do
    [[ -z "$r" ]] && continue
    if [[ "$r" == *localhost* || "$r" == *127.0.0.1* ]]; then
      items+=("$r" "Zenoh router already running on this machine")
    else
      items+=("$r" "Zenoh router found on the network")
    fi
  done
  items+=(install "Install Zenoh on this machine" manual "Manually enter a router address")
  if [[ "$MODE" == DN && ${#found[@]} -gt 0 && -n "${found[0]}" ]]; then def="${found[0]}"; fi
  TRUNK="$(wt_menu "Comms trunk: the Zenoh router everything talks through." "$def" "${items[@]}")"
  if [[ "$TRUNK" == manual ]]; then
    TRUNK="$(wt_input "Router endpoint, e.g. tcp/nidavellir:7447 or tcp/192.168.20.3:7447" "tcp/")"
  fi
  [[ "$TRUNK" == install ]] && ENDPOINT="tcp/localhost:7447" || ENDPOINT="$TRUNK"

  # 4. Mode: the voice loop (stt-tts)
  while true; do
    SPEECH="$(wt_menu "Mode: how you talk to your agents." voice \
      voice  "Voice loop: speech-to-text in, text-to-speech out (stt-tts)" \
      manual "Manual Input Mode: typed text in and out (coming later)")"
    [[ "$SPEECH" != manual ]] && break
    wt_msg "Manual Input Mode isn't built yet (it's on the feature-upgrade list)."
  done
  SAH="install"
  if [[ "$TRUNK" != install ]]; then
    local have="no"
    if [[ -n "${AAH_FAKE_SAH:-}" ]]; then have="$AAH_FAKE_SAH"; else have="$(aah sah "$ENDPOINT")"; fi
    if [[ "$have" == yes ]]; then
      SAH="$(wt_menu "A switchboard-at-home hub already answers on $ENDPOINT." existing \
        existing "Use it (recommended: two hubs on one trunk would collide)" \
        install  "Install another switchboard-at-home + stt-tts here")"
    fi
  fi

  # 5. LLM
  LLM="$(wt_menu "LLM: the model your agents think with." install \
    install "Install LangGraph + Ollama here (default; ${PLAN_MODEL}, ${PLAN_NUM_PARALLEL} slot(s))" \
    ollama  "Use an Ollama server you already run (this machine or another)" \
    openai  "Use an OpenAI-compatible server or API (llama.cpp, vLLM, LM Studio, OpenAI...)")"
  LLM_URL="" LLM_MODEL="$PLAN_MODEL" LLM_KEY_FILE=""
  case "$LLM" in
    install)
      LLM_MODEL="$(wt_input "Model to pull (chosen for $(( PLAN_VRAM_MB / 1024 )) GB of GPU memory)." "$PLAN_MODEL")" ;;
    ollama)
      LLM_URL="$(wt_input "Ollama URL" "http://localhost:11434")"
      LLM_MODEL="$(wt_input "Model name on that server" "$PLAN_MODEL")" ;;
    openai)
      LLM_URL="$(wt_input "Base URL (ends in /v1), e.g. http://192.168.20.3:8080/v1" "http://")"
      LLM_MODEL="$(wt_input "Model name" "")"
      local key
      key="$(wt_password "API key (leave empty if the server needs none). Stored in a file only the agents' service user can read, never in the config.")"
      if [[ -n "$key" ]]; then
        mkdir -p "$CONF_DIR"; ( umask 077; printf '%s\n' "$key" > "$CONF_DIR/llm.key" )
        LLM_KEY_FILE="$CONF_DIR/llm.key"
      fi ;;
  esac

  # 6. Database (the agents' memory)
  DB="install" DB_DSN=""
  if [[ "$MODE" == DN ]]; then
    DB="$(wt_menu "Database: where agents keep conversations and data." install \
      install "Install PostgreSQL on this machine (default)" \
      dsn     "Use an existing PostgreSQL (connection string)")"
    if [[ "$DB" == dsn ]]; then
      DB_DSN="$(wt_input "Connection string, e.g. postgresql://agents@nidavellir/agents (password asked next; never saved)" "postgresql://")"
    fi
  fi

  # 7. When things run
  STARTUP="$(wt_menu "When should the agents run?" ondemand \
    ondemand "On demand: run 'sah-agents' to start everything, Ctrl-C stops it (default)" \
    boot     "Always: start at boot and keep running (a dedicated machine)")"

  # 8. Resources, then confirm
  wt_msg "Resource plan for this machine (change later in /etc/sah-agents/config.toml):

  Agent pool:  CPUs ${PLAN_POOL_CPUS}, ${PLAN_POOL_CPU_QUOTA} CPU time, ${PLAN_POOL_MEMORY_MAX} memory
  Model server: CPUs ${PLAN_LLM_CPUS}    Agents: CPUs ${PLAN_AGENT_CPUS}
  The rest of the machine stays yours."

  wt_yesno "Ready to install:

  Mode:        $MODE
  Your name:   $NAME  (release phrase: \"$NAME out\")
  Comms trunk: $( [[ "$TRUNK" == install ]] && echo "install Zenoh here" || echo "$ENDPOINT" )
  Voice loop:  $( [[ "$SAH" == install ]] && echo "install switchboard-at-home + stt-tts here" || echo "use the hub on the trunk" )
  LLM:         $LLM ${LLM_URL:+($LLM_URL)} ${LLM_MODEL}
  Database:    $( [[ "$DB" == install ]] && echo "install PostgreSQL here" || echo "$DB_DSN" )
  Agents:      simon (the router), $( [[ "$STARTUP" == boot ]] && echo "started at boot" || echo "on demand" ). Add others later.

Continue?" || { echo "Nothing installed. Your answers were not saved."; exit 0; }

  mkdir -p "$CONF_DIR"
  {
    echo "# Agents-At-Home answers ($(date -Iseconds)). Re-run: ./install.sh --answers $ANSWERS"
    for v in MODE NAME TRUNK ENDPOINT SPEECH SAH LLM LLM_URL LLM_MODEL LLM_KEY_FILE DB DB_DSN STARTUP \
             PLAN_POOL_CPUS PLAN_LLM_CPUS PLAN_AGENT_CPUS PLAN_POOL_CPU_QUOTA \
             PLAN_POOL_MEMORY_MAX PLAN_NUM_PARALLEL; do
      printf '%s=%q\n' "$v" "${!v}"
    done
  } > "$ANSWERS"
  echo "Saved your answers to $ANSWERS"
}

# --- components -------------------------------------------------------------------------------
component() {   # component NAME -> path to a checkout (sibling of this repo, or cloned into $SRC)
  local name="$1"
  if [[ -d "$HERE/../$name/.git" ]]; then (cd "$HERE/../$name" && pwd); return; fi
  if [[ -d "$SRC/$name/.git" ]]; then
    run git -C "$SRC/$name" pull --ff-only >&2
  else
    run mkdir -p "$SRC" >&2
    run git clone "$GITHUB/$name" "$SRC/$name" >&2
  fi
  echo "$SRC/$name"
}

# --- the install ------------------------------------------------------------------------------
install_hub() {
  say "Hub: the local web page for status, agents and settings (runs as aah_user)"
  local HUB=/opt/agents-at-home ADMIN=aah_user DIRECT=/opt/sah-agents/bin/sah-agents
  run sudo install -d -m 0755 "$HUB"
  run sudo rm -rf "$HUB/aah"
  run sudo cp -r "$HERE/aah" "$HUB/aah"
  run_sh "sudo find '$HUB/aah' -name __pycache__ -prune -exec rm -rf {} +"
  run sudo chmod -R a+rX "$HUB"
  run mkdir -p "$HOME/.local/bin"
  # Your 'aah' command: acts as aah_user, who owns the hub's key and the agents' config.
  if (( DRY )); then echo "+ (write $HOME/.local/bin/aah)"
  else
    cat > "$HOME/.local/bin/aah" <<LAUNCHER
#!/bin/sh
# Agents-At-Home: 'aah hub url' (the hub's link), 'aah hub' (run the hub by itself).
# Runs as $ADMIN (sudo), who owns the hub's key and the agents' config.
exec sudo -u $ADMIN env HOME=/var/lib/aah PYTHONPATH="$HUB" AAH_SAH_AGENTS="$DIRECT" /usr/bin/python3 -m aah "\$@"
LAUNCHER
  fi
  run chmod +x "$HOME/.local/bin/aah"
  # Runs as aah_user, on demand with the agents. Standard library only: the system Python.
  # No NoNewPrivileges: it applies changes through pkexec, which the polkit rule allows aah_user.
  local unit
  unit="[Unit]
Description=Agents-At-Home hub (http://127.0.0.1:7480)
After=network.target

[Service]
Type=simple
User=$ADMIN
Environment=HOME=/var/lib/aah
Environment=PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
Environment=PYTHONPATH=$HUB
Environment=AAH_SAH_AGENTS=$DIRECT
Environment=PYTHONUNBUFFERED=1
WorkingDirectory=/
ExecStart=/usr/bin/python3 -m aah hub
Restart=on-failure
RestartSec=3
PrivateTmp=yes
ProtectHome=yes

[Install]
WantedBy=multi-user.target"
  if (( DRY )); then echo "+ (write /etc/systemd/system/aah-hub.service)"
  else printf '%s\n' "$unit" | sudo tee /etc/systemd/system/aah-hub.service >/dev/null; fi
  run sudo systemctl daemon-reload
  if [[ "${STARTUP:-ondemand}" == boot ]]; then
    run sudo systemctl enable --now aah-hub.service
  else
    run sudo systemctl disable aah-hub.service
  fi
}

install_all() {
  command -v apt-get >/dev/null 2>&1 || die "this installer needs apt (Debian/Ubuntu)"
  (( DRY )) || sudo -v || die "needs sudo"

  local apt_pkgs=(git python3-venv nftables)
  [[ "$DB" == install ]] && apt_pkgs+=(postgresql)
  say "System packages: ${apt_pkgs[*]}"
  run sudo apt-get install -y "${apt_pkgs[@]}"

  if [[ "$TRUNK" == install ]]; then
    say "Comms trunk: installing Zenoh (zenohd)"
    if ! command -v zenohd >/dev/null 2>&1; then
      run sudo install -d -m 0755 /etc/apt/keyrings
      run_sh "curl -fsSL https://download.eclipse.org/zenoh/debian-repo/zenoh-public-key | sudo gpg --dearmor --yes --output /etc/apt/keyrings/zenoh-public-key.gpg"
      run_sh "echo 'deb [signed-by=/etc/apt/keyrings/zenoh-public-key.gpg] https://download.eclipse.org/zenoh/debian-repo/ /' | sudo tee /etc/apt/sources.list.d/zenoh.list >/dev/null"
      run sudo apt-get update
      run sudo apt-get install -y zenohd
    fi
    if (( DRY )) || systemctl list-unit-files zenohd.service >/dev/null 2>&1; then
      run sudo systemctl enable --now zenohd.service
    else
      say "zenohd has no service file: writing one"
      run_sh "printf '[Unit]\nDescription=Zenoh router\nAfter=network-online.target\nWants=network-online.target\n\n[Service]\nExecStart=$(command -v zenohd)\nRestart=on-failure\nDynamicUser=yes\n\n[Install]\nWantedBy=multi-user.target\n' | sudo tee /etc/systemd/system/zenohd.service >/dev/null"
      run sudo systemctl daemon-reload
      run sudo systemctl enable --now zenohd.service
    fi
  fi

  local SAH_DIR STT_DIR AG_DIR
  SAH_DIR="$(component switchboard-at-home)"      # sah-agents uses its client code either way
  AG_DIR="$(component sah-agents)"

  if [[ "$SPEECH" == voice && "$SAH" == install ]]; then
    say "Voice loop: stt-tts, then switchboard-at-home"
    STT_DIR="$(component stt-tts)"
    run "$STT_DIR/install.sh" --cli --yes
    run "$SAH_DIR/install.sh"
    run "$HOME/.local/bin/sah" config set zenoh.connect "$ENDPOINT"
    run "$SAH_DIR/install.sh" --service
  fi

  if [[ "$LLM" == install ]] && ! command -v ollama >/dev/null 2>&1; then
    say "LLM: installing Ollama"
    run_sh "curl -fsSL https://ollama.com/install.sh | sh"
  fi

  say "Agents: sah-agents with simon"
  local SA="$HOME/.local/bin/sah-agents"
  run env SAH_PATH="$SAH_DIR" SAH_AGENTS_USER_NAME="$NAME" "$AG_DIR/install.sh"
  run "$SA" config set user.name "$NAME"
  run "$SA" config set zenoh.connect "$ENDPOINT"
  run "$SA" config add service.agents simon          # add: a re-run keeps agents you added
  run "$SA" config set service.autostart "$( [[ "${STARTUP:-ondemand}" == boot ]] && echo true || echo false )"
  run "$SA" config set service.pool_cpus "$PLAN_POOL_CPUS"
  run "$SA" config set service.llm_cpus "$PLAN_LLM_CPUS"
  run "$SA" config set service.agent_cpus "$PLAN_AGENT_CPUS"
  run "$SA" config set service.pool_cpu_quota "$PLAN_POOL_CPU_QUOTA"
  run "$SA" config set service.pool_memory_max "$PLAN_POOL_MEMORY_MAX"
  case "$LLM" in
    install|ollama)
      run "$SA" config set llm.provider ollama
      run "$SA" config set ollama.model "$LLM_MODEL"
      run "$SA" config set ollama.num_parallel "$PLAN_NUM_PARALLEL"
      [[ "$LLM" == ollama ]] && run "$SA" config set ollama.base_url "$LLM_URL" ;;
    openai)
      run "$SA" config set llm.provider openai
      run "$SA" config set llm.base_url "$LLM_URL"
      run "$SA" config set llm.model "$LLM_MODEL"
      [[ -n "$LLM_KEY_FILE" ]] && run "$SA" config set llm.api_key_file /etc/sah-agents/llm.key ;;
  esac
  if [[ "$DB" == dsn ]]; then
    run "$SA" config set db.connections.local "$DB_DSN"
    run "$SA" config set db.store local
  fi

  run "$SA" config add service.extra_units aah-hub.service
  run env SAH_PATH="$SAH_DIR" "$AG_DIR/install.sh" --service
  install_hub

  local restart=0
  if [[ -n "$LLM_KEY_FILE" ]]; then
    say "LLM: API key for the agents (readable by their service user only)"
    run sudo install -o root -g sah-agents -m 0640 "$LLM_KEY_FILE" /etc/sah-agents/llm.key
    restart=1
  fi
  if [[ "$DB" == dsn ]]; then
    say "Database: password for the agents' connection"
    local pw="$DB_PW"
    if [[ -n "$pw" ]]; then
      local host port dbname user
      eval "$(DSN="$DB_DSN" "$PY" -c 'import os,shlex; from urllib.parse import urlparse
u = urlparse(os.environ["DSN"])
print(f"host={shlex.quote(u.hostname or \"localhost\")} port={u.port or 5432} dbname={shlex.quote(u.path.lstrip(\"/\"))} user={shlex.quote(u.username or \"\")}")')"
      run sudo install -d -o sah-agents -g sah-agents -m 0700 /var/lib/sah-agents
      printf '%s:%s:%s:%s:%s\n' "$host" "$port" "$dbname" "$user" "$pw" |
        if (( DRY )); then echo "+ (write /var/lib/sah-agents/.pgpass)"; cat >/dev/null;
        else sudo tee -a /var/lib/sah-agents/.pgpass >/dev/null; fi    # add: apply keeps the agents' lines
      run sudo chown sah-agents:sah-agents /var/lib/sah-agents/.pgpass
      run sudo chmod 600 /var/lib/sah-agents/.pgpass
      restart=1
    fi
  fi
  (( restart )) && run_sh "sudo systemctl restart 'sah-agent@*'"

  if [[ "$LLM" == install ]]; then
    say "LLM: pulling $LLM_MODEL (Ollama gets internet only for the pull)"
    run "$SA" ollama pull "$LLM_MODEL"
  fi

  say "Checking"
  if [[ "${STARTUP:-ondemand}" == boot ]]; then
    (( DRY )) || sleep 10
    run "$SA" check || true
  fi
  cat <<EOF

Agents-At-Home is installed.
  Start:  $( [[ "${STARTUP:-ondemand}" == boot ]] && echo "running now and at every boot" || echo "run 'sah-agents' (Ctrl-C stops everything), or 'sah-agents up' / 'down'" )
  Talk:   choose simon on your phone, then "<agent>, <task>" (a 2 s pause sends it).  "$NAME out" releases.
  Hub:    'aah hub url' prints the link (the hub runs while the agents do; 'aah hub' runs it by itself)
  Admin:  the agents' config belongs to aah_user; 'sah-agents' and 'aah' act as it (sudo)
          Agents, settings, the guide and the inbox are there; Apply writes the services.
  Logs:   journalctl -u 'sah-agent@*' -f
EOF
}

# --- the install, in one progress window --------------------------------------------------
# Every step's output goes to a log; the window shows a bar and the current step. On a
# failure it shows where it stopped and the end of the log.
clear_screen() { [[ -t 1 ]] && clear; return 0; }
install_with_progress() {
  local log state total rc
  mkdir -p "$LOG_DIR"
  log="$LOG_DIR/install-$(date +%Y%m%d-%H%M%S).log"
  state="$(mktemp)"
  ln -sfn "$log" "$LOG_DIR/latest.log"           # the newest log, always at the same path
  clear_screen
  echo "Agents-At-Home needs sudo for the install; asking once now."
  sudo -v || die "sudo is needed to install"
  # Keep sudo's ticket fresh while the window is up (no prompt can show behind it).
  ( while sleep 50; do sudo -n -v 2>/dev/null || exit; done ) &
  local keepalive=$!
  total="$(DRY=1 install_all 2>/dev/null | grep -c '^== ' || true)"
  (( total > 0 )) || total=1
  exec 3> >("${DLG_ENV[@]}" "$WT" --backtitle "$TITLE installer" --title "Installing" \
              --gauge "Starting..." 10 78 0)
  local gauge=$!
  PROGRESS_FD=3 PROGRESS_TOTAL="$total" PROGRESS_STATE="$state"
  set +e
  ( set -e; install_all ) </dev/null >>"$log" 2>&1
  rc=$?
  set -e
  PROGRESS_FD=""
  exec 3>&-
  wait "$gauge" 2>/dev/null || true
  kill "$keepalive" 2>/dev/null || true
  if (( rc == 0 )); then
    dlg --title "Installed" --msgbox "$(sed -n '/^Agents-At-Home is installed/,$p' "$log")

Full log: $LOG_DIR/latest.log" 22 90
    clear_screen
    sed -n '/^Agents-At-Home is installed/,$p' "$log"
    echo
    echo "Full log: $log"
    echo "     (or: $LOG_DIR/latest.log)"
  else
    dlg --title "Install stopped" --msgbox "Stopped at: $(cat "$state" 2>/dev/null || echo 'the start')

Last lines of the log:
$(tail -n 12 "$log" | cut -c1-86)

Full log: $LOG_DIR/latest.log" 24 92
    clear_screen
    echo "Install stopped at: $(cat "$state" 2>/dev/null)"
    echo
    tail -n 20 "$log"
    echo
    echo "Full log: $log"
    echo "     (or: $LOG_DIR/latest.log)"
  fi
  rm -f "$state"
  return "$rc"
}

# --- main -----------------------------------------------------------------------------------
if (( HUB_ONLY )); then
  [[ -x /opt/sah-agents/bin/sah-agents ]] || die "install sah-agents' services first (its install.sh --service)"
  STARTUP="$(sudo -u aah_user /opt/sah-agents/bin/sah-agents config get service.autostart | grep -q true && echo boot || echo ondemand)"
  run sudo -u aah_user /opt/sah-agents/bin/sah-agents config add service.extra_units aah-hub.service
  install_hub
  echo
  echo "Hub installed. Link: aah hub url   (it starts with the agents: sah-agents up)"
  exit 0
fi
bootstrap
need_dialog
steady_screen
if (( ASK )); then
  ask
else
  [[ -f "$ANSWERS" ]] || die "no answers file at $ANSWERS"
  # shellcheck disable=SC1090
  source "$ANSWERS"
fi
(( ASK_ONLY )) && { clear_screen; echo "Answers saved; nothing installed (--ask-only)."; exit 0; }
if [[ "$DB" == dsn ]] && (( ! DRY )); then
  DB_PW="$(wt_password "Password for $DB_DSN (empty if none). Kept for this install only, never saved.")"
fi
if (( DRY )) || [[ ! -t 1 ]]; then
  clear_screen
  install_all                                    # a plan, or no screen: plain output
else
  install_with_progress
fi
