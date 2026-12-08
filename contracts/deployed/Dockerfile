ARG TICKETING_IMAGE
FROM ${TICKETING_IMAGE}
USER root
# Test-only tooling; the production image and dependency files are unchanged.
RUN /usr/local/bin/python -m pip install --no-cache-dir --target /opt/contract-tools 'jsonschema[format]>=4.23,<5'
COPY contracts/deployed/probe.py /opt/contracts/probe.py
COPY contracts/deployed/baselines /opt/contracts/baselines
ENV PYTHONPATH=/opt/contract-tools
USER appuser
ENTRYPOINT ["python", "/opt/contracts/probe.py"]
