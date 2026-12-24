#!/usr/bin/env bash
# Installs GHZ Deploy on Ubuntu 24.04, or updates it. Safe to run again: your config, your env files, your sites and
# your proxy files are never overwritten.
#
#   ./install.sh tunnel      a new server. Visitors come through a Cloudflare tunnel, no port is opened
#   ./install.sh direct      a new server. Ports 80 and 443 are opened, certificates come from Let's Encrypt
#   ./install.sh existing    a server that already runs Docker, a Traefik and maybe sites. Only the command, its config
#                            and its timers are added. Docker, the proxy, the tunnel and the firewall are not touched
#                            Also the folder and the units of the buttons on the dashboard, which do nothing until you allow it
#
#   --dry-run          say everything that would be done, change nothing
#   --yes              do not ask
#   --files-only DIR   write the files under DIR instead of /, and only say the commands (used by the tests)
#
# "tunnel" and "direct" stop, before changing anything, on a server where something already runs.
set -euo pipefail

SOURCE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
MODE='' DRY='' YES='' ROOT='' FILES_ONLY='' TYPED="$0${*:+ $*}"

die() { echo "install.sh: $*" >&2; exit 1; }
say() { printf '\n== %s\n' "$*"; }

while (($#)); do
  case $1 in
    tunnel | direct | existing) MODE=$1 ;;
    --dry-run) DRY=1 ;;
    --yes) YES=1 ;;
    --files-only) ROOT=${2:-}; FILES_ONLY=1; [[ -n $ROOT ]] || die '--files-only needs a folder'; shift ;;
    -h | --help) sed -n '2,16s/^# \{0,1\}//p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) die "unknown option: $1 (see --help)" ;;
  esac
  shift
done

REQUESTS=$ROOT/var/lib/sites-requests
ETC=$ROOT/etc/sites LIB=$ROOT/usr/local/lib/sites PROXY=$ROOT/opt/proxy TUNNEL=$ROOT/opt/tunnel STATE=$ROOT/var/lib/sites
DAEMON=$ROOT/etc/docker/daemon.json
INSTALLED=$ETC/installed # the mode, written before anything else: what is here since then was put by this script

if [[ -z $DRY$FILES_ONLY ]]; then
  ((EUID == 0)) || die "run it as root: sudo $TYPED"
  # shellcheck source=/dev/null
  [[ $(. /etc/os-release && echo "$ID $VERSION_ID") == 'ubuntu 24.04' ]] || die 'written for Ubuntu 24.04'
fi

# The second time, the mode is known.
if [[ -f $INSTALLED ]]; then
  CHOSEN=$(cat "$INSTALLED")
  [[ -z $MODE || $MODE == "$CHOSEN" ]] || die "this server was installed in \"$CHOSEN\" mode. Run it without a mode, or with that one"
  MODE=$CHOSEN
fi
[[ -n $MODE ]] || die "say what this server is:
  sudo $0 direct      a new server, its ports 80 and 443 are open to visitors. The simplest
  sudo $0 tunnel      a new server, visitors come through a Cloudflare tunnel and no port is open
  sudo $0 existing    a server that already runs Docker and a Traefik"

# What already runs here. Only looks.

FOUND=()
CONTAINERS=''
if command -v docker >/dev/null; then
  if CONTAINERS=$(docker ps -a --format '{{.Names}} ({{.Image}}, {{.State}})' 2>/dev/null); then
    while read -r line; do
      [[ -z $line ]] || FOUND+=("container    $line")
    done <<<"$CONTAINERS"
  else
    FOUND+=('Docker       installed, but it does not answer: its containers are unknown (are you root?)')
  fi
fi
if [[ -e $DAEMON ]] && ! cmp -s "$DAEMON" "$SOURCE/system/daemon.json"; then
  FOUND+=("Docker       its settings: $DAEMON")
fi
for folder in "$PROXY" "$TUNNEL" "$ROOT/opt/cloudflared" "$ROOT/etc/cloudflared" "$ROOT/etc/traefik"; do
  if [[ -d $folder && -n $(ls -A "$folder") ]]; then FOUND+=("folder       $folder"); fi
done
if [[ -e $ROOT/etc/systemd/system/cloudflared.service ]]; then FOUND+=('tunnel       cloudflared.service'); fi
# Read once, to the end: with `pipefail`, a `grep -q` that stops at the first match made a long list look empty.
if command -v ss >/dev/null && LISTENING=$(ss -Hltnp 2>/dev/null); then
  TAKEN=" $(awk '{ n = split($4, part, ":"); printf "%s ", part[n] }' <<<"$LISTENING")"
  for port in 80 443 8080; do
    [[ $TAKEN == *" $port "* ]] || continue
    WHO=$(awk -v port=":$port" '!said && substr($4, length($4) - length(port) + 1) == port && match($0, /users:\(\("[^"]+/) { print substr($0, RSTART + 9, RLENGTH - 9); said = 1 }' <<<"$LISTENING")
    WHO=${WHO//[^[:alnum:] ._:\/-]/} # any user may listen on 8080, and chooses this name
    FOUND+=("port $port    ${WHO:-something} listens on it")
  done
elif [[ $MODE != existing && ! -f $INSTALLED ]]; then
  die "\"ss\" does not answer, so nobody knows if ports 80, 443 and 8080 are free. Nothing was changed. Install it (apt-get install iproute2), then run this again"
fi

if ((${#FOUND[@]})) && [[ ! -f $INSTALLED ]]; then
  echo 'Already on this server:'
  printf '  %s\n' "${FOUND[@]}"
  echo
  if [[ $MODE != existing ]]; then
    cat <<STOP
"$MODE" is for a new server: it writes the settings of Docker, restarts it, closes the ports of the containers and starts
its own proxy. That could cut what runs here, so it stops. Nothing was changed.

  - If you no longer use any of this, stop it or remove it yourself, then run this again.
STOP
    if command -v docker >/dev/null; then
      cat <<STOP
  - To add GHZ Deploy next to what runs, and keep your proxy, your tunnel and your Docker as they are:
      sudo $0 existing --dry-run      what it would write
      sudo $0 existing
    Then follow "A server that already runs" in engine/README.md.
STOP
    else
      echo '  - To keep it, take another server: GHZ Deploy only goes next to a Docker and a Traefik that already run.'
    fi
    [[ -z $DRY ]] || exit 0
    exit 1
  fi
fi
COMMAND=$ROOT/usr/local/bin/sites
if [[ -e $COMMAND || -L $COMMAND ]] && [[ $(readlink "$COMMAND") != /usr/local/lib/sites/bin/sites ]]; then
  die "$COMMAND is another program: move it away first. Nothing was changed"
fi
if [[ $MODE == existing ]] && ! command -v docker >/dev/null; then
  die '"existing" needs a server with Docker and a Traefik. For a new one: tunnel or direct'
fi

# Docker restarts at most once: when it has no settings yet and runs nothing.
SET_DOCKER=''
if [[ $MODE != existing && ! -e $DAEMON && -z $CONTAINERS ]]; then SET_DOCKER=1; fi

# What will happen, said before anything is done.

is() { if [[ -e $1 ]]; then echo "$2"; else echo "$3"; fi; }
echo "GHZ Deploy, \"$MODE\" mode:"
echo
echo '  command     /usr/local/bin/sites, code in /usr/local/lib/sites (this version replaces the one before)'
echo "  config      $(is "$ETC/config.json" '/etc/sites/config.json exists: left alone' '/etc/sites/config.json is written')"
echo '  timers      sites-poll, sites-report and sites-previews, every minute. The last one does nothing until a site has previews'
echo '  backups     sites-backup, every night. It does nothing until you give it a key and set backups.auto'
echo '  requests    /var/lib/sites-requests, read by sites-requests. Off until "requests" in the config allows something'
echo '  builds      limited in memory and processes, after the sites for the CPU (sitesbuild.slice). Previews too (sitespreviews.slice)'
if [[ $MODE == existing ]]; then
  cat <<'PLAN'

Not touched: Docker and its settings, every container, the proxy and its routes, the tunnel, the firewall.
Docker is not restarted.
PLAN
else
  echo "  Docker      $(command -v docker >/dev/null || echo 'installed from its own repository, ')$([[ -n $SET_DOCKER ]] && echo '/etc/docker/daemon.json is written, then Docker restarts' || echo 'its settings are left alone')"
  echo "  proxy       $(is "$PROXY/compose.yml" '/opt/proxy exists: your files are left alone, missing ones are added' 'Traefik in /opt/proxy')"
  if [[ $MODE == tunnel ]]; then
    echo "  tunnel      $(is "$TUNNEL/tunnel.env" '/opt/tunnel/tunnel.env exists: left alone' 'cloudflared in /opt/tunnel, started once tunnel.env has a token')"
    echo '  firewall    containers closed to the Internet'
  else
    echo '  firewall    containers closed to the Internet, except ports 80 and 443 of the proxy'
  fi
fi
echo
echo 'SSH, UFW, users, swap and system updates are not touched in any mode.'
echo

if [[ -z $YES$DRY$FILES_ONLY ]]; then
  read -r -p 'Go on? [y/N] ' answer || die 'nobody can answer here: add --yes. Nothing was done'
  [[ $answer == [yY]* ]] || die 'nothing was done'
fi

# The token of the tunnel is asked for here, so one run is enough. It goes in a file for root only: never shown, never in a command.
token_in() { # TEXT: the token alone, or the whole command that Cloudflare shows with it
  local shape='eyJ[A-Za-z0-9_=+/-]{40,}'
  if [[ $1 =~ $shape ]]; then printf '%s' "${BASH_REMATCH[0]}"; fi
}
TOKEN=''
if [[ $MODE == tunnel && -z $YES$DRY && -t 0 ]] && ! grep -qs '^TUNNEL_TOKEN=.' "$TUNNEL/tunnel.env"; then
  echo 'The token of your tunnel. In Cloudflare: Zero Trust, Networks, Tunnels, "Create a tunnel", Cloudflared. Copy the command it'
  echo 'shows and paste it here (nothing shows while you paste), or press Enter to do it later.'
  read -r -s -p 'Token: ' pasted
  echo
  TOKEN=$(token_in "$pasted")
  if [[ -n $pasted && -z $TOKEN ]]; then echo 'No token was found in what you pasted: nothing is kept, run this again to paste another.'; fi
fi

# Every change goes through these functions, so --dry-run tells exactly what the real run does.

system() { # a command that changes the system
  if [[ -n $DRY$FILES_ONLY ]]; then echo "would run: $*"; else "$@"; fi
}
folder() { # MODE FOLDER: made if missing. The rights of one that exists are not changed
  if [[ -d $2 ]]; then return; elif [[ -n $DRY ]]; then echo "would make: $2"; else install -d -m "$1" "$2"; fi
}
ours() { # FROM TO MODE: replaced at each version
  if [[ -n $DRY ]]; then echo "would write: $2"; else install -m "$3" "$1" "$2"; fi
}
yours() { # FROM TO MODE: written once, then never touched
  if [[ -e $2 ]]; then
    cmp -s "$1" "$2" || echo "left alone: $2"
  elif [[ -n $DRY ]]; then
    echo "would write: $2"
  else
    install -m "$3" "$1" "$2"
    echo "written: $2"
  fi
}
apt_update() { # the daily update of Ubuntu holds this lock for a while on a new server, and apt-get does not wait for this one
  local said
  for _ in {1..60}; do
    if said=$(LC_ALL=C apt-get update -q 2>&1); then return; fi
    [[ $said == *'Could not get lock'* ]] || break
    echo 'Ubuntu is looking for its updates. Trying again in 10 seconds.'
    sleep 10
  done
  echo "$said" >&2
  return 1
}
install_docker() {
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  # shellcheck source=/dev/null
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" >/etc/apt/sources.list.d/docker.list
  apt_update
  apt-get install -q -y -o DPkg::Lock::Timeout=600 docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
}

# A config that this version cannot read stops every deployment. Better to know it now: when going back to an older version, it is common.
# -I: Python would look for its own modules in the current folder first, which may belong to someone else.
if [[ -f $ETC/config.json ]] && command -v python3 >/dev/null; then
  PROBLEM=$(python3 -I -B -c 'import sys
sys.path.insert(0, sys.argv[2])
from sites import config, errors
try:
    config.load(sys.argv[1])
except errors.UserError as e:
    print(e)' "$ETC/config.json" "$SOURCE") || die 'the config could not be tried with this version. Nothing was changed'
  [[ -z $PROBLEM ]] || die "this version does not take your config: $PROBLEM. Correct it, then run this again. Nothing was changed"
fi

say 'packages'
# Only what is missing, and no service is restarted by the way (needrestart does that on Ubuntu, Docker included).
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l
MISSING=()
need() { command -v "$1" >/dev/null || MISSING+=("$2"); }
need git git
need gpg gnupg
need openssl openssl
need python3 python3
need ssh-keygen openssh-client
need nano nano
if [[ $MODE != existing ]]; then
  need curl curl
  need iptables iptables
  [[ -e /etc/ssl/certs/ca-certificates.crt ]] || MISSING+=(ca-certificates)
fi
if ((${#MISSING[@]})); then
  system apt_update
  system apt-get install -q -y -o DPkg::Lock::Timeout=600 "${MISSING[@]}"
fi
command -v docker >/dev/null || system install_docker
[[ -n $DRY$FILES_ONLY ]] || docker compose version >/dev/null 2>&1 || die 'docker compose is missing: install docker-compose-plugin'

say 'the command'
folder 700 "$ETC"
# The units of the version before that this one does not have: their command is gone, and a timer would fail every minute.
UNITS=$ROOT/etc/systemd/system
if [[ -f $LIB/units ]]; then
  while read -r unit; do
    [[ $unit =~ ^sites[a-z-]*@?\.(service|timer|path|slice)$ && ! -e $SOURCE/system/$unit && -f $UNITS/$unit ]] || continue
    [[ $unit == *@* ]] || system systemctl disable --now "$unit"
    if [[ -n $DRY ]]; then echo "would remove: $UNITS/$unit"; else rm "$UNITS/$unit"; fi
  done <"$LIB/units"
fi
if [[ -z $DRY && ! -f $INSTALLED ]]; then echo "$MODE" >"$INSTALLED"; fi
folder 700 "$ETC/keys"
folder 700 "$ETC/gnupg"
for f in "$LIB/bin" "$LIB/sites" "$ROOT/usr/local/bin" "$ROOT/etc/systemd/system" "$ROOT/opt/sites" "$STATE" "$STATE/deploys"; do folder 755 "$f"; done
# Where the dashboard leaves what it asks for. Its container runs as the user 1000, and nobody else may write there.
system install -d -m 700 -o 1000 -g 1000 "$REQUESTS"
if [[ -n $DRY ]]; then
  echo "would write: $LIB (the code), $ROOT/usr/local/bin/sites (a link to it)"
else
  for f in "$SOURCE"/sites/*.py; do ours "$f" "$LIB/sites/" 644; done
  for f in "$SOURCE"/bin/*; do ours "$f" "$LIB/bin/" 755; done
  for d in "$SOURCE"/templates/*/; do
    folder 755 "$LIB/templates/$(basename "$d")"
    for f in "$d"*; do ours "$f" "$LIB/templates/$(basename "$d")/" 644; done
  done
  for f in "$SOURCE"/templates/*.yml; do ours "$f" "$LIB/templates/" 644; done
  ln -sfn /usr/local/lib/sites/bin/sites "$ROOT/usr/local/bin/sites"
  sed -n 's/^  "version": "\(.*\)",$/\1/p' "$SOURCE/../package.json" >"$LIB/version"
fi
yours "$SOURCE/system/config.$MODE.json" "$ETC/config.json" 600
ours "$SOURCE/github/known_hosts" "$ETC/known_hosts" 644
ours "$SOURCE/github/web-flow.gpg" "$ETC/web-flow.gpg" 644
system gpg --homedir "$ETC/gnupg" --batch -q --import "$ETC/web-flow.gpg" # the key GitHub signs merges with
for unit in sites-poll sites-report sites-previews; do
  for kind in service timer; do ours "$SOURCE/system/$unit.$kind" "$ROOT/etc/systemd/system/$unit.$kind" 644; done
done
for kind in service timer; do ours "$SOURCE/system/sites-backup.$kind" "$ROOT/etc/systemd/system/sites-backup.$kind" 644; done
for unit in sites-requests.path sites-requests.timer sites-requests.service sites-requests@.service; do
  ours "$SOURCE/system/$unit" "$ROOT/etc/systemd/system/$unit" 644
done
for unit in sitesbuild.slice sitesbuild-previews.slice sitespreviews.slice; do ours "$SOURCE/system/$unit" "$ROOT/etc/systemd/system/$unit" 644; done
[[ $MODE == existing ]] || ours "$SOURCE/system/sites-firewall.service" "$ROOT/etc/systemd/system/sites-firewall.service" 644
[[ -n $DRY ]] || (cd "$SOURCE/system" && ls -- *.service *.timer *.path *.slice) >"$LIB/units"
# It lasts as long as a page shows the log of an app, with the code it started with. A page that is open starts it again.
system systemctl stop sites-requests@logs || true
system systemctl daemon-reload

if [[ $MODE != existing ]]; then
  say 'Docker'
  folder 755 "$ROOT/etc/docker"
  system systemctl enable --now docker
  if [[ -n $SET_DOCKER ]]; then
    yours "$SOURCE/system/daemon.json" "$DAEMON" 644
    system systemctl restart docker
  fi
  system systemctl enable sites-firewall.service
  system systemctl restart sites-firewall.service

  say 'proxy'
  folder 755 "$PROXY"
  folder 755 "$PROXY/routes"
  yours "$SOURCE/proxy/$MODE/compose.yml" "$PROXY/compose.yml" 644
  yours "$SOURCE/proxy/$MODE/traefik.yml" "$PROXY/traefik.yml" 644
  yours "$SOURCE/proxy/$MODE/_shared.yml" "$PROXY/routes/_shared.yml" 644
  if [[ $MODE == direct ]]; then
    folder 700 "$PROXY/certificates"
    system chown 65532:65532 "$PROXY/certificates" # the user Traefik runs as
  fi
  system docker compose -p proxy -f "$PROXY/compose.yml" up -d --wait
  system sites connect # a proxy that was made again has left the networks of the sites
fi
if [[ $MODE == tunnel ]]; then
  say 'tunnel'
  folder 755 "$TUNNEL"
  yours "$SOURCE/tunnel/compose.yml" "$TUNNEL/compose.yml" 644
  yours /dev/null "$TUNNEL/tunnel.env" 600
  if [[ -n $TOKEN ]]; then printf 'TUNNEL_TOKEN=%s\n' "$TOKEN" >>"$TUNNEL/tunnel.env"; fi
  if grep -qs '^TUNNEL_TOKEN=.' "$TUNNEL/tunnel.env"; then
    system docker compose -p tunnel -f "$TUNNEL/compose.yml" up -d
  else
    echo 'no tunnel yet: its token is missing'
  fi
fi

say 'timers'
system systemctl enable --now sites-poll.timer sites-report.timer sites-previews.timer
system systemctl enable --now sites-backup.timer
system systemctl enable --now sites-requests.timer sites-requests.path

[[ -z $DRY ]] || { say 'dry run: nothing was changed'; exit 0; }
say 'done'
if [[ $MODE == existing ]]; then
  echo "Now check \"proxy\" and \"paths\" in $ETC/config.json: the container of your Traefik, the address where it answers in"
  echo 'plain HTTP on this server, and the folder it reads its routes from. "sudo sites doctor" says if they are right.'
  echo 'Then, in engine/README.md: "A server that already runs"'
  exit 0
fi

# What is left to type, and nothing that is already done.
STEP=0
step() { STEP=$((STEP + 1)); printf '\n%s. %s\n' "$STEP" "$1"; }
if [[ $MODE == tunnel ]] && ! grep -qs '^TUNNEL_TOKEN=.' "$TUNNEL/tunnel.env"; then
  step 'Give the token of your Cloudflare tunnel. This asks for it:'
  echo "     sudo $0"
fi
if ! grep -q '"app": *"[^"]' "$ETC/config.json"; then
  NAME=sites-$(uname -n | cut -d. -f1 | tr -cd 'A-Za-z0-9-' | cut -c1-20)-$(od -An -N2 -tx1 /dev/urandom | tr -d ' \n') # unique on GitHub
  step 'Let this server read your private repos. For a public one, skip this.'
  echo '   - Open this page and click "Create GitHub App". Note its App ID:'
  echo "     https://github.com/settings/apps/new?name=$NAME&url=https://github.com&public=false&webhook_active=false&contents=read&metadata=read"
  echo '   - There, "Generate a private key" (a file is downloaded), then "Install App" and choose the repos.'
  echo '   - On your computer, with the address of this server:'
  LOGIN='root@SERVER' # who is connected now can connect again: root often cannot
  if [[ ${SUDO_USER:-root} != root ]]; then LOGIN="$SUDO_USER@SERVER sudo"; fi
  echo "     ssh $LOGIN sites github connect APP_ID < the-key.pem"
  echo '     Then delete that file: whoever has it can read these repos.'
fi
if ! grep -q '"repo"' "$ETC/config.json"; then
  step 'Your first site. This looks at the repo, writes what it needs, and says what is left before it is online:'
  echo '     sudo sites new shop me/shop www.example.com'
fi
if ((STEP == 0)); then echo 'Up to date. How your sites are: sudo sites'; fi
printf '\nIf something does not work: sudo sites doctor\n'
