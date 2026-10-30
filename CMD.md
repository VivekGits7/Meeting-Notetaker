# Meeting Note Taker on the VM

Update the code in the VM checkout first. Every Compose command below reads `.env` explicitly. To apply saved VM settings, copy `vm.env` to `.env` in that service directory first. `--build` builds the current code and `--force-recreate` reloads the configuration. Keep `down` without `-v` to preserve stored data.

## Attendee

### Redeploy

Bots that are in a meeting drop while Attendee is down, so run this between meetings.

```bash
cd /home/appadmin/meeting-notetaker/attendee   # go to the Attendee folder
docker network inspect meeting-notetaker-network >/dev/null 2>&1 || docker network create meeting-notetaker-network   # create the shared network if missing
docker compose --env-file .env -f docker-compose.yml down --remove-orphans   # stop and remove the old containers, data stays
docker compose --env-file .env -f docker-compose.yml up -d --build --force-recreate   # rebuild current code and reload .env
docker compose --env-file .env -f docker-compose.yml ps                      # show that every container is up
```

### Logs

All Attendee services together, each line starts with the service name:

```bash
cd /home/appadmin/meeting-notetaker/attendee   # go to the Attendee folder
docker compose --env-file .env -f docker-compose.yml logs -f --tail 100               # last 100 lines of every service, then live
```

One service at a time, run only the line you need:

```bash
cd /home/appadmin/meeting-notetaker/attendee              # go to the Attendee folder
docker compose --env-file .env -f docker-compose.yml logs -f --tail 100 attendee-app             # dashboard and bot API
docker compose --env-file .env -f docker-compose.yml logs -f --tail 100 attendee-worker          # bots joining and recording meetings
docker compose --env-file .env -f docker-compose.yml logs -f --tail 100 attendee-scheduler       # launches bots at their join time
docker compose --env-file .env -f docker-compose.yml logs -f --tail 100 attendee-postgres        # Attendee database
docker compose --env-file .env -f docker-compose.yml logs -f --tail 100 attendee-redis           # job queue between the services
```
          
## Backend

### Redeploy

```bash
cd /home/appadmin/meeting-notetaker/backend   # go to the backend folder
docker network inspect meeting-notetaker-network >/dev/null 2>&1 || docker network create meeting-notetaker-network   # create the shared network if missing
docker compose --env-file .env -f docker-compose.yml down --remove-orphans   # stop and remove the old container, also ones under an old name
docker compose --env-file .env -f docker-compose.yml up -d --build --force-recreate   # rebuild current code and reload .env
docker compose --env-file .env -f docker-compose.yml ps                      # show that the container is up
```

### Logs

```bash
cd /home/appadmin/meeting-notetaker/backend      # go to the backend folder
docker compose --env-file .env -f docker-compose.yml logs -f --tail 100 meeting-notetaker-backend     # last 100 backend lines, then live
```

### Migrate the database

```bash
cd /home/appadmin/meeting-notetaker/backend                    # go to the backend folder
bash database/run_migration.sh database/migrations/<file>.sql   # run the SQL file on the backend database
```

The script runs each file inside `doe-postgres` on the `attendee-mom` database in one transaction and stops at the first error. Migration files are not committed, so copy the file to the VM first. Bare names such as `meeting.sql auth.sql` run the full schema from `backend/database/`.

## Frontend

### Redeploy

```bash
cd /home/appadmin/meeting-notetaker/frontend   # go to the frontend folder
docker network inspect meeting-notetaker-network >/dev/null 2>&1 || docker network create meeting-notetaker-network   # create the shared network if missing
docker compose --env-file .env -f docker-compose.yml down --remove-orphans   # stop and remove the old container, also ones under an old name
docker compose --env-file .env -f docker-compose.yml up -d --build --force-recreate   # rebuild current code and reload .env
docker compose --env-file .env -f docker-compose.yml ps                      # show that the container is up
```

### Logs

```bash
cd /home/appadmin/meeting-notetaker/frontend     # go to the frontend folder
docker compose --env-file .env -f docker-compose.yml logs -f --tail 100 meeting-note-taker-frontend    # last 100 frontend lines, then live
```
