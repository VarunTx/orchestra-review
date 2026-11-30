#!/bin/sh
# Usage numbers for review.varuntx.us and the command line, from the persisted count log on the Nitro.
#   ssh nitro 'sh -s' < web/stats.sh
# "report" lines are people who ran a report on their own logs in the browser (the example report is not counted).
# "cli" lines are weekly pings: one per install per ISO week, so distinct ids per week are weekly active installs.
c=$(docker ps -qf name=orchestra-review-web | head -1)
log() { docker exec "$c" cat /var/log/counts/counts.log; }
echo "site visits:            $(log | grep -c ' visit$')"
echo "site reports (own logs): $(log | grep -c ' report$')"
echo "CLI installs ever seen: $(log | awk '$2=="cli"{print $3}' | sort -u | wc -l)"
echo "CLI installs active in 2+ weeks: $(log | awk '$2=="cli"{print $3}' | sort | uniq -c | awk '$1>=2' | wc -l)"
echo "weekly active installs (ISO week: installs):"
log | awk '$2=="cli"{print substr($1,1,10), $3}' | while read d id; do echo "$(date -d "$d" +%G-W%V 2>/dev/null || echo "$d") $id"; done | sort -u | awk '{n[$1]++} END{for (w in n) print "  " w ": " n[w]}' | sort
