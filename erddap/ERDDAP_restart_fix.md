# ERDDAP on seashell: new datasets need a container restart — how to fix

Written 2026-12-15. Applies to https://github.com/USF-IMARS/erddap-config and the
ERDDAP docker container on `seashell.marine.usf.edu`.

## The problem

`docker-compose.yml` mounts single files into the container:

```yaml
- '/root/docker_volumes/erddap-config/setup.xml:/usr/local/tomcat/content/erddap/setup.xml'
- '/root/docker_volumes/erddap-config/datasets.xml:/usr/local/tomcat/content/erddap/datasets.xml'
```

A single-file mount is tied to the exact file that existed when the container
started. The root cron job on seashell pulls the repo every 30 minutes. When
`git pull` updates `datasets.xml`, git writes a new file instead of changing the
old one in place, so the container keeps reading the old copy until it is
restarted.

Seen 2026-12-15: the host's `datasets.xml` had the new `moda_sst4_1d_gom` entry
(`grep -c` = 3), the container's copy did not (`docker exec erddap grep -c ...` = 0).
`sudo docker restart erddap` fixed it.

Until one of the fixes below is applied, every new or changed dataset needs:

```
sudo docker restart erddap
```

## Fix 1 (recommended): mount the folder instead of the files

In `docker-compose.yml`, replace the two lines above with one:

```yaml
      # erddap content dir (setup.xml, datasets.xml, images/) = this repo:
      - '/root/docker_volumes/erddap-config:/usr/local/tomcat/content/erddap'
```

- The container then always sees the current files. ERDDAP picks up new or
  changed datasets at its next reload (about every 15 minutes) with no restart.
- The repo is already laid out as an ERDDAP content folder (`setup.xml`,
  `datasets.xml`, `images/` at the top; its README calls it the "content dir").

To apply (once):

1. Commit the `docker-compose.yml` change to `erddap-config` (main).
2. On seashell, as root, after the cron pull (or `git pull` by hand):

   ```
   cd /root/docker_volumes/erddap-config
   git pull
   docker compose up -d
   ```

   `up -d` recreates the container with the new mount (1–2 minutes downtime).
3. Check https://erddap.marine.usf.edu/erddap/status.html: all datasets load,
   no new errors.

Not covered by this fix: `web.xml`, `messages.xml` and the Seascapes palette
(`Seascapes.cpt`) are still single-file mounts with the same behaviour. They
rarely change; restart the container after editing them.

Check after the first restart: the container now sees the whole repo, including
`certs_old_2026/` and `.git`. ERDDAP should ignore them, but look at the status
page for errors.

## Fix 2 (smaller): restart from the pull cron job

Leave `docker-compose.yml` alone and change seashell's root crontab line
(`sudo crontab -e`) from

```
*/30 * * * * cd /root/docker_volumes/erddap-config ; /usr/bin/git checkout main && /usr/bin/git pull
```

to

```
*/30 * * * * cd /root/docker_volumes/erddap-config && /usr/bin/git checkout -q main && OLD=$(git rev-parse HEAD:datasets.xml) && /usr/bin/git pull -q && [ "$(git rev-parse HEAD:datasets.xml)" != "$OLD" ] && docker restart erddap
```

The container restarts only when `datasets.xml` actually changed. Downside:
every dataset change briefly takes ERDDAP down, and a restart is slow with ~36
datasets.

## Recommendation

Fix 1. Both fixes need root on seashell and (Fix 1) a commit to `erddap-config`;
neither can be done from manglillo.
