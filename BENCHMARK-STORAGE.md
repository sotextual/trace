# Archive an offline benchmark

Build from the repository root with Docker. Use a new filename for each run.
The first command below builds the image. The second keeps all output local.

~~~sh
docker build -t trace:local .
python3 tools/archive_benchmark.py trace:local trial-01.tar.gz
tar -tzf trial-01.tar.gz
~~~

The runner resolves the image ID, starts a network-isolated container and copies
only the expected reports. The manifest records the image ID, Python arguments
and SHA-256 checksums. Keep the image available to repeat the run.

## Optional cloud storage

Each example starts a fresh benchmark. Substitute an existing private bucket.
The host needs a configured AWS CLI v2 with conditional PUT support or a current
Google Cloud CLI. Credentials stay on the host. Storage and request charges may apply.

~~~sh
python3 tools/archive_benchmark.py trace:local trial-02.tar.gz --bucket s3://my-bucket
python3 tools/archive_benchmark.py trace:local trial-03.tar.gz --bucket gs://my-bucket
~~~

Grant s3:PutObject or storage.objects.create under the trace/ prefix.
Uploads use a create-only precondition. A duplicate object fails the upload
and leaves the new local archive available for inspection. The runner does
not provision infrastructure or change bucket permissions.
This runs the synthetic benchmark with seed 2027 and 20 cases per kind. Human annotations and held-out conversations are excluded.
