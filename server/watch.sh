#!/bin/sh
# Opens each address and, if every one answers 200, reports to Healthchecks.io. Healthchecks.io sends an email when the
# reports stop, so it also notices when this machine is asleep, off or offline. Run it from cron:
#   */5 * * * * /path/to/watch.sh https://hc-ping.com/<id> https://example.com https://other.example.com
# Each check of /readyz wakes the database, so check that one hourly: every 5 minutes would use up Neon's free hours.
set -eu
: "${2:?usage: watch.sh REPORT_URL ADDRESS...}"
report=$1; shift
problems=
for address; do
  code=$(curl -s -o /dev/null -m 10 -w '%{http_code}' "$address") || code="$code (curl error $?)"  # a page can say 200, then break off
  [ "$code" = 200 ] || problems="$problems$address answered $code
"
done
[ -n "$problems" ] || exec curl -fsS -o /dev/null -m 10 --retry 3 --retry-all-errors "$report"
# /log keeps a note of what was wrong without counting as a report, so one bad moment sends no email.
curl -fsS -o /dev/null -m 10 --retry 3 --data-raw "$problems" "$report/log" || true
exit 1
