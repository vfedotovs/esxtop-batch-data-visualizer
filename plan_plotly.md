# Plan: dockerized interactive HTML report

Goal: do this with Docker only, with no Python install on the host.

```sh
esxtop-viz html capture.csv report-0155
open report-0155/report.html
```

becomes

```sh
make docker-serve CSV=capture.csv      # then open http://localhost:8080
```

## Design

- **One image, two modes.** The default command stays the upload UI (gunicorn).
  The report server is another command in the same image: `esxtop-viz serve`.
- **`esxtop-viz serve` = `html` + a web server.** It writes `report.html` with
  the existing code, then serves that one file with the Python standard library.
  It never lists directories or serves the capture.
- **Ports.** 5000 inside the container, so the image `HEALTHCHECK` works in both
  modes; 8080 on the host, published on 127.0.0.1 only. The server has no
  authentication, and reports contain VM and host names.
- **The capture is bind-mounted read-only**, never copied into the image.
- **A separate compose file.** Compose interpolates a whole file, so a required
  `ESXTOP_CSV` in `docker-compose.yml` would break a plain `docker compose up`.

## Action items

Each item is one issue, one branch and one pull request. An item starts when the
items it depends on are merged.

| # | Item | Issue | Depends on | Main files |
|---|---|---|---|---|
| 1 | Install plotly in the image and put `esxtop-viz` on `PATH` | #91 | - | `Dockerfile`, `requirements.txt` |
| 2 | HTTP server module for `report.html` | #92 | - | `src/esxtop_visualizer/serve.py` |
| 3 | `esxtop-viz serve` command | #93 | 2 | `src/esxtop_visualizer/cli.py` |
| 4 | `make docker-html` and `make docker-serve` | #94 | 1, 3 | `Makefile` |
| 5 | `docker-compose.report.yml` | #95 | 1, 3 | `docker-compose.report.yml` |
| 6 | CI job: build the image and smoke-test it | #96 | 1, 3 | `.github/workflows/ci.yml`, `scripts/docker_smoke.sh` |
| 7 | README documentation | #97 | 1, 3 | `README.md` |
| 8 | Release, then build and run the image locally | #98 | 1-7 | `src/esxtop_visualizer/__init__.py` |

Status is tracked in the issues, not here.

## Done when

- `make docker-serve CSV=<capture>` serves the interactive report on
  `http://localhost:8080`, and Ctrl-C or `docker stop` ends it cleanly.
- `make docker-html CSV=<capture>` writes `report.html` to the host.
- The upload UI behaves as before.
- CI builds the image and checks both modes on every pull request.
- A release is tagged, and its image has been built and run locally.

## Out of scope

- Publishing the image to Docker Hub.
- Authentication, TLS, or serving several captures from one container.
- Adding the HTML report to the upload UI.
