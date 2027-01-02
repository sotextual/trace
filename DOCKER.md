# Run Trace locally

The image runs the stateless HTTP verifier as UID 10001. It does not authenticate requests or execute provider actions. Keep the service private and use trusted input from your backend.

Cache the Python base image once while online, then build and test from the repository root.

```sh
docker pull python:3.12-slim
docker build --network=none -t trace:local .
tools/smoke_docker.sh trace:local
```

The smoke test uses a read-only container with external networking disabled. It checks Docker health on a custom port, sends two synthetic fixtures over loopback (one expected pass and one expected violation), and runs the benchmark CLI. It removes its container on exit. It does not test any cloud service.

To run the service, bind it to the local machine.

```sh
docker run --rm --read-only -p 127.0.0.1:8080:8080 trace:local
```

From a second terminal, try a synthetic request.

```sh
curl -fsS http://127.0.0.1:8080/health
curl -fsS -H 'Content-Type: application/json' --data-binary @examples/nominal.json http://127.0.0.1:8080/verify
```

To use another container port, set `PORT` and adjust the container side of the port mapping. The health check follows `PORT`. The offline build depends on the package remaining free of third-party runtime dependencies.
