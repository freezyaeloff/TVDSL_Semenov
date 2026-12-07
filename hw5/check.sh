#!/bin/sh
set -eu

mode=${1:-all}
case "$mode" in
    all|fixed|stall|bad_ack) ;;
    *) printf 'Запуск: sh check.sh [all|fixed|stall|bad_ack]\n' >&2; exit 2 ;;
esac

spin=${SPIN:-spin}
if ! command -v "$spin" >/dev/null; then
    printf 'Нужен Spin. Укажите абсолютный путь в SPIN или добавьте spin в PATH.\n' >&2
    exit 2
fi

source_dir=$(CDPATH= cd "$(dirname "$0")" && pwd)
scratch=$(mktemp -d "${TMPDIR:-/tmp}/hw5.XXXXXXXX")
trap 'rm -rf "$scratch"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
cp "$source_dir/request_reply.pml" "$scratch/"
cd "$scratch"

run_mode() {
    variant=$1
    shift
    printf '\nМодель: %s\n' "$variant"
    "$spin" "$@" -a request_reply.pml > claims.txt
    if [ "$(uname -s)" = Darwin ] && [ -z "${CC:-}" ]; then
        xcrun --sdk macosx cc -O2 -DNOREDUCE -o pan pan.c
    else
        "${CC:-cc}" -O2 -DNOREDUCE -o pan pan.c
    fi

    for name in no_error one_pending valid_ack reply finish_ack; do
        ./pan -a -b -m1000 -w12 -n -N "$name" > search.txt
        errors=$(sed -n 's/.*errors: \([0-9][0-9]*\).*/\1/p' search.txt)
        states=$(awk '$2 == "states," && $3 == "stored" {print $1}' search.txt)
        expected=0
        case "$variant/$name" in
            stall/reply|bad_ack/no_error|bad_ack/valid_ack|bad_ack/finish_ack) expected=1 ;;
        esac
        if [ "$errors" != "$expected" ] || [ -z "$states" ] ||
           grep -q 'max search depth too small' search.txt; then
            cat search.txt >&2
            exit 1
        fi
        if [ "$errors" = 0 ]; then
            printf '  %-12s PASS  errors=%s  stored=%s\n' "$name" "$errors" "$states"
        else
            printf '  %-12s FAIL  errors=%s  stored=%s\n' "$name" "$errors" "$states"
            grep -E '^pan:1: (assertion violated|acceptance cycle)' search.txt
            ./pan -N "$name" -r > trace.txt
            grep -E '^[A-Z]+ -> [A-Z]+ |^<<<<<START OF CYCLE>>>>>' trace.txt
        fi
    done
}

"$spin" -V
case "$mode" in
    fixed) run_mode fixed ;;
    stall) run_mode stall -DALLOW_STALL ;;
    bad_ack) run_mode bad_ack -DSPURIOUS_ACK ;;
    all)
        run_mode fixed
        run_mode stall -DALLOW_STALL
        run_mode bad_ack -DSPURIOUS_ACK
        ;;
esac
