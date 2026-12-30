#!/usr/bin/env bash
# In T3, request a private operator session. Desktop users can still use scrcpy.
set -euo pipefail

control() {
  kubectl -n android exec deployment/android -c control -- \
    /usr/bin/python3 -I -S /control/control.py "$1"
}

if [[ $# != 1 ]]; then echo "Usage: $0 login|pause|resume|web|check" >&2; exit 2; fi
case "$1" in
  login|pause|resume|web|check) ;;
  *) echo "Usage: $0 login|pause|resume|web|check" >&2; exit 2 ;;
esac

if [[ -n ${KUBERNETES_SERVICE_HOST:-} || ${HOSTNAME:-} == t3code-* || $1 == web || $1 == check ]]; then
  phone="$HOME/.local/share/t3-android"
  if [[ ! -x "$phone/venv/bin/python" || ! -r "$phone/android_mcp.py" ]]; then
    echo "Missing T3 Android client. See docs/runbooks/android.md." >&2
    exit 1
  fi
  if [[ $1 == pause ]]; then
    exec "$phone/venv/bin/python" -I "$phone/android_mcp.py" pause
  fi
  if [[ $1 == check ]]; then
    exec "$phone/venv/bin/python" -I "$phone/android_mcp.py" operator-check
  fi
  # This command can only pause and request access. Authentik identifies
  # the operator in their own browser. Never print a session token here.
  "$phone/venv/bin/python" -I "$phone/android_mcp.py" operator
  echo "Agent 已暫停。請於 5 分鐘內在獲准網絡的私人瀏覽器開啟"
  echo "https://android.dummysui.monster/"
  echo "使用 Authentik 登入。如要交接，選「交給 Agent」再按「確認恢復」，毋須開啟手機畫面或 yuu。"
  echo "如要自行操作，選「顯示手機畫面」。只在手機畫面輸入帳戶及驗證碼。關閉頁面會保留暫停狀態。"
  exit 0
fi

if [[ $1 == pause || $1 == resume ]]; then control "$1"; exit 0; fi
for tool in adb scrcpy kubectl; do
  command -v "$tool" >/dev/null || { echo "Missing $tool" >&2; exit 1; }
done
kubectl -n android rollout status deployment/android --timeout=40m

# kubectl connects to loopback in the Pod. Never expose the ADB server on the LAN.
log=$(mktemp)
forward=
logged_in=0
cleanup() {
  if [[ -n "$forward" ]] && kill -0 "$forward" 2>/dev/null; then
    kill "$forward"
    wait "$forward" || [[ $? == 143 ]]
  fi
  rm -f -- "$log"
  if [[ "$logged_in" == 1 ]]; then control end-login; fi
}
trap cleanup EXIT
control begin-login
logged_in=1
echo "Control stays paused after scrcpy closes. Leave all sign-in screens before running $0 resume."
kubectl -n android port-forward --address 127.0.0.1 deployment/android \
  15037:5037 27183:27183 >"$log" 2>&1 &
forward=$!
for ((i = 0; i < 100; ++i)); do
  if grep -Fq '127.0.0.1:15037 -> 5037' "$log" &&
     grep -Fq '127.0.0.1:27183 -> 27183' "$log"; then
    export ADB_SERVER_SOCKET=tcp:127.0.0.1:15037
    adb -s emulator-5554 shell am start -W -a android.intent.action.VIEW \
      -d 'market://details?id=com.yuurewards.app' -p com.android.vending
    scrcpy --serial=emulator-5554 --force-adb-forward --port=27183 --no-audio --no-clipboard-autosync
    # Propagate any tunnel or lock cleanup failure on a normal close.
    trap - EXIT
    cleanup
    exit 0
  fi
  if ! kill -0 "$forward" 2>/dev/null; then break; fi
  sleep 0.1
done
echo "Port-forward unavailable. Check kubectl access and local ports 15037 and 27183." >&2
exit 1
