# Move the VM to the Meeting Notetaker setup

One-time switch from the single `docker-compose.yml` in `/home/appadmin/mom-meeting-attendee-bot` to three separate stacks in `/home/appadmin/meeting-notetaker`. The Attendee database, its accounts, API key, `tcg_teams` login and transcription keys move across unchanged. The backend database on `doe-postgres` is not touched.

Before you start:

- Run this between meetings. Bots that are in a meeting drop when the old stack stops in step 6.
- Run one block at a time and check its output before the next one.
- Everything sensitive goes into `~/meeting-notetaker-backup`, which only your user can read.
- The old Attendee volumes are only read, never changed, and stay until step 12. Steps 1 to 5 change nothing that is running.
- Never run `docker compose down -v` or `docker volume prune`.
- Never paste `.env` values or the database dump into chat.

## 1. Back up everything, the old stack is still running

```bash
B=~/meeting-notetaker-backup
mkdir -p $B && chmod 700 $B                                  # private backup folder
cd /home/appadmin/mom-meeting-attendee-bot
cp docker-compose.yml $B/old-docker-compose.yml              # old compose file, for a rollback
cp .env $B/root.env                                          # old root settings, has the Attendee DB password
cp attendee/.env $B/attendee.env                             # Attendee secrets and encryption key
cp backend/.env $B/backend.env                               # backend secrets
[ -f frontend/.env ] && cp frontend/.env $B/frontend.env     # frontend settings, if the file exists
docker exec attendee-postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > $B/attendee-db.dump   # full Attendee database dump
docker inspect attendee-postgres --format '{{ index .Config.Labels "com.docker.compose.project" }}' > $B/old-project.txt   # old project name
docker inspect attendee-postgres --format '{{range .Mounts}}{{if eq .Destination "/data/postgres"}}{{.Name}}{{end}}{{end}}' > $B/old-volumes.txt   # old database volume
docker inspect attendee-redis --format '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}' >> $B/old-volumes.txt            # old Redis volume
docker exec attendee-postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "SELECT (SELECT count(*) FROM accounts_user), (SELECT count(*) FROM bots_project), (SELECT count(*) FROM bots_apikey), (SELECT count(*) FROM bots_botlogingroup), (SELECT count(*) FROM bots_bot)"' > $B/counts-before.txt   # users, projects, API keys, login groups, bots
docker tag tcg-attendee:latest tcg-attendee:before-migration           # keep the old images for a rollback
docker tag tcg-mom-backend:latest tcg-mom-backend:before-migration
docker tag tcg-mom-frontend:latest tcg-mom-frontend:before-migration
chmod 600 $B/*                                               # only your user can read the files
ls -la $B && cat $B/old-project.txt $B/old-volumes.txt $B/counts-before.txt   # show what was saved
```

Check before going on:

- `attendee-db.dump` is bigger than 0 bytes.
- `old-project.txt` shows `mom-meeting-attendee-bot`.
- `old-volumes.txt` has two lines, normally `mom-meeting-attendee-bot_attendee-postgres-data` and `mom-meeting-attendee-bot_attendee-redis-data`.
- `counts-before.txt` shows five numbers like `2|1|1|1|57`. Step 8 compares against them.

## 2. Rename the folder

The old containers keep running, they do not depend on the folder name.

```bash
cd /home/appadmin
mv mom-meeting-attendee-bot meeting-notetaker    # rename the project folder
```

## 3. Copy the new code

Copy the new code into `/home/appadmin/meeting-notetaker` the way you always do. It is fine if the copy replaces `.env` files, the next step puts the VM's own back.

## 4. Put back the VM's settings and add the new ones

```bash
B=~/meeting-notetaker-backup
cd /home/appadmin/meeting-notetaker
cp $B/attendee.env attendee/.env                             # VM's own Attendee secrets, same encryption key
cp $B/backend.env backend/.env                               # VM's own backend secrets
[ -f $B/frontend.env ] && cp $B/frontend.env frontend/.env   # VM's own frontend settings
echo >> attendee/.env
for key in PUBLIC_HOST ATTENDEE_PORT ATTENDEE_DB_NAME ATTENDEE_DB_USER ATTENDEE_DB_PASSWORD; do
  sed -i "/^$key=/d" attendee/.env                           # drop any older copy of the key
  grep "^$key=" $B/root.env >> attendee/.env                 # take the value the old stack used
done
sed -i '/^ATTENDEE_DOMAIN=/d' attendee/.env && echo "ATTENDEE_DOMAIN=" >> attendee/.env   # raw IP only, no domain
echo >> backend/.env
for key in BACKEND_PORT DB_NETWORK; do
  sed -i "/^$key=/d" backend/.env
  grep "^$key=" $B/root.env >> backend/.env                  # backend port and the doe-postgres network
done
sed -i 's|^APP_NAME=.*|APP_NAME=Meeting Note Taker|' backend/.env   # new app name
touch frontend/.env && sed -i '/^FRONTEND_PORT=/d' frontend/.env
grep "^FRONTEND_PORT=" $B/root.env >> frontend/.env           # frontend port
chmod 600 attendee/.env backend/.env frontend/.env            # only your user can read them
grep -E '^(PUBLIC_HOST|ATTENDEE_PORT|ATTENDEE_DB_NAME|ATTENDEE_DB_USER|ATTENDEE_DOMAIN)=' attendee/.env   # show the new Attendee values
grep -c '^ATTENDEE_DB_PASSWORD=' attendee/.env                # prints 1 when the password is there
```

You should see your VM IP, `9903`, `attendee`, `attendee`, an empty `ATTENDEE_DOMAIN=`, and `1`.

## 5. Check the three new compose files read their settings

```bash
cd /home/appadmin/meeting-notetaker/attendee && docker compose config -q && echo "attendee ok"
cd /home/appadmin/meeting-notetaker/backend && docker compose config -q && echo "backend ok"
cd /home/appadmin/meeting-notetaker/frontend && docker compose config -q && echo "frontend ok"
```

All three must print `ok`. An error here names the missing setting, fix it in that folder's `.env` before step 6.

## 6. Stop the old three services

Downtime starts here.

```bash
B=~/meeting-notetaker-backup
P=$(cat $B/old-project.txt)
docker ps -a --filter label=com.docker.compose.project=$P --format '{{.Names}}'    # the old containers
docker stop mom-frontend mom-backend attendee-scheduler attendee-worker attendee-app  # apps first
docker stop -t 60 attendee-redis attendee-postgres                                    # then the data, cleanly
docker rm mom-frontend mom-backend attendee-scheduler attendee-worker attendee-app attendee-redis attendee-postgres   # remove containers, volumes stay
docker network rm ${P}_mom-network                                                     # old network
docker volume ls --filter name=attendee                                                # old volumes are still there
```

The first command should list exactly these seven containers. If it shows other names, stop and ask before going on.

## 7. Copy the Attendee data into the new volumes

```bash
B=~/meeting-notetaker-backup
OLD_PG=$(sed -n 1p $B/old-volumes.txt)
OLD_REDIS=$(sed -n 2p $B/old-volumes.txt)
cd /home/appadmin/meeting-notetaker/attendee
docker network inspect meeting-notetaker-network >/dev/null 2>&1 || docker network create meeting-notetaker-network   # shared network
docker compose create attendee-postgres attendee-redis        # creates the new empty volumes, starts nothing
docker run --rm -v "$OLD_PG":/from:ro -v meeting-notetaker-attendee_attendee-postgres-data:/to alpine sh -c '[ -z "$(ls -A /to)" ] || { echo "STOP: the new volume is not empty"; exit 1; }; cp -a /from/. /to/ && chown "$(stat -c %u:%g /from)" /to && chmod "$(stat -c %a /from)" /to && echo "database copied"'
docker run --rm -v "$OLD_REDIS":/from:ro -v meeting-notetaker-attendee_attendee-redis-data:/to alpine sh -c '[ -z "$(ls -A /to)" ] || { echo "STOP: the new volume is not empty"; exit 1; }; cp -a /from/. /to/ && chown "$(stat -c %u:%g /from)" /to && chmod "$(stat -c %a /from)" /to && echo "redis copied"'
docker run --rm -v "$OLD_PG":/old:ro -v meeting-notetaker-attendee_attendee-postgres-data:/new:ro alpine du -sh /old /new   # both sizes should match
```

The old volumes are mounted read-only, so the copy can never change them. It also refuses to write into a volume that already has data.

## 8. Start Attendee and check the data came across

```bash
cd /home/appadmin/meeting-notetaker/attendee
docker compose up -d --build              # build and start, waits until attendee-app is healthy
docker compose ps                         # every service up, attendee-app healthy
docker exec attendee-postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "SELECT (SELECT count(*) FROM accounts_user), (SELECT count(*) FROM bots_project), (SELECT count(*) FROM bots_apikey), (SELECT count(*) FROM bots_botlogingroup), (SELECT count(*) FROM bots_bot)"'   # counts now
cat ~/meeting-notetaker-backup/counts-before.txt     # counts before, must be the same
docker compose logs attendee-app | grep -i "password authentication failed" || echo "database login ok"
```

The two count lines must match. If you see `password authentication failed`, the password in `attendee/.env` is not the old one, go to [Roll back](#roll-back).

## 9. Start the backend

```bash
cd /home/appadmin/meeting-notetaker/backend
docker compose up -d --build              # build and start the backend
docker compose ps                         # container up, then healthy after about 30 seconds
docker compose exec meeting-notetaker-backend curl -s -o /dev/null -w "%{http_code}\n" http://attendee-app:8000/health/   # backend reaches Attendee, prints 200
curl -s http://localhost:9902/health      # backend answers on the VM
```

## 10. Start the frontend

```bash
cd /home/appadmin/meeting-notetaker/frontend
docker compose up -d --build              # build and start the frontend
docker compose ps                         # container up
curl -s -o /dev/null -w "%{http_code}\n" http://localhost:9901          # console page, prints 200
curl -s -o /dev/null -w "%{http_code}\n" http://localhost:9901/health   # frontend reaches the backend, prints 200
```

## 11. Test it end to end

1. Attendee dashboard: `http://<VM_IP>:9903`
2. Meeting Note Taker console: `http://<VM_IP>:9901`
3. Backend API docs: `http://<VM_IP>:9902/docs`

```bash
cd /home/appadmin/meeting-notetaker/attendee
docker compose logs -f --tail 100 attendee-worker    # bot joining and recording, Ctrl+C to stop
```

From now on, use `CMD.md` for redeploys and logs.

## 12. Clean up, after a few days of everything working

```bash
B=~/meeting-notetaker-backup
cd /home/appadmin/meeting-notetaker
rm -f docker-compose.yml .env.example .env           # old root files, copies are in the backup folder
docker volume rm $(cat $B/old-volumes.txt)            # old Attendee volumes
docker rmi tcg-attendee:before-migration tcg-mom-backend:before-migration tcg-mom-frontend:before-migration   # old images
```

Keep `~/meeting-notetaker-backup` until you are sure. It holds every secret and a full copy of the Attendee database, so delete it with `rm -rf ~/meeting-notetaker-backup` once you no longer need it, never copy it off the VM unencrypted.

## Roll back

Use this only if steps 8 to 10 fail and you want the old setup running again. It works until step 12, because the old volumes and images are untouched.

```bash
B=~/meeting-notetaker-backup
P=$(cat $B/old-project.txt)
cd /home/appadmin/meeting-notetaker/frontend && docker compose down    # stop the new stacks, data stays
cd /home/appadmin/meeting-notetaker/backend && docker compose down
cd /home/appadmin/meeting-notetaker/attendee && docker compose down
docker tag tcg-attendee:before-migration tcg-attendee:latest           # old images back
docker tag tcg-mom-backend:before-migration tcg-mom-backend:latest
docker tag tcg-mom-frontend:before-migration tcg-mom-frontend:latest
cd /home/appadmin/meeting-notetaker
cp $B/attendee.env attendee/.env && cp $B/backend.env backend/.env     # old settings back
docker compose -p "$P" -f $B/old-docker-compose.yml --env-file $B/root.env --project-directory /home/appadmin/meeting-notetaker up -d   # old stack on the old volumes
docker compose -p "$P" -f $B/old-docker-compose.yml --env-file $B/root.env --project-directory /home/appadmin/meeting-notetaker ps
```

Anything created in the new stack after step 8, like new bots, is not in the old volumes.
