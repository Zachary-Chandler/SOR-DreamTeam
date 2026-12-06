# Same image as the db, so psql matches the server (schema.sql needs psql 18 for \restrict).
# The pipeline scripts are standard-library Python; numpy + opencv are added for embed_faces.py,
# evaluate_matching.py and cctv_client.py.
FROM postgres:18

RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-pip \
 && rm -rf /var/lib/apt/lists/*
COPY facematch/requirements.txt /tmp/facematch-requirements.txt
RUN pip3 install --no-cache-dir --break-system-packages -r /tmp/facematch-requirements.txt

# The repo is bind-mounted here by docker-compose, so script edits apply without a rebuild.
WORKDIR /app
ENTRYPOINT []
CMD ["bash"]
