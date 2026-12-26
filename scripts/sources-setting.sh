# Which library `up` and `up-dev` start: sourced by both, with $env_file and $repository_root set.
# Reads only the two settings it names, and prints no value.

# The value Compose will use: the shell's own variable wins over the line in .env.
setting() {
  if printenv "$1" >/dev/null; then
    printenv "$1"
  elif [ -f "$env_file" ]; then
    sed -n "s/^[[:space:]]*\(export[[:space:]]\{1,\}\)\{0,1\}$1[[:space:]]*=[[:space:]]*//p" "$env_file" |
      tail -n 1 |
      tr -d '\r' |
      sed -e 's/^"\([^"]*\)".*/\1/; t' -e "s/^'\([^']*\)'.*/\1/; t" -e 's/^#.*//; s/[[:space:]]\{1,\}#.*//; s/[[:space:]]*$//'
  fi
}

refuse() {
  echo "$1" >&2
  exit 1
}

sources_path=$(setting RUNBACK_SOURCES_PATH)

# Never fall back to the demo folders for the owner's own recordings (D4 criterion 108).
if [ "$(setting RUNBACK_MODE)" = real ]; then
  [ -n "$sources_path" ] ||
    refuse 'Runback did not start: RUNBACK_MODE is real, but RUNBACK_SOURCES_PATH is empty. Set it in .env to the folder that holds your recordings.'

  # As Compose reads it: relative to the repository, with ~ as the home folder. A value with a variable
  # in it is left to Compose, which also refuses a folder that is not there.
  case "$sources_path" in
    *'$'*) folder= ;;
    '~' | '~/'*) folder=$HOME${sources_path#?} ;;
    /*) folder=$sources_path ;;
    *) folder=$repository_root/$sources_path ;;
  esac

  [ -z "$folder" ] || [ -d "$folder" ] ||
    refuse 'Runback did not start: the folder in RUNBACK_SOURCES_PATH does not exist. Mount the NAS first, or correct the line in .env.'
fi
