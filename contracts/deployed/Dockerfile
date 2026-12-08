ARG TICKETING_IMAGE
FROM ${TICKETING_IMAGE}
USER root
# Test-only tooling; the production image and dependency files are unchanged.
RUN /usr/local/bin/python -m pip install --no-cache-dir --target /opt/contract-tools 'jsonschema[format]>=4.23,<5' 'pytest>=8,<10' pytest-django
COPY contracts/deployed/probe.py /opt/contracts/probe.py
COPY contracts/deployed/service_auth_probe.py /opt/contracts/service_auth_probe.py
COPY simulators/validator-sim/validator_sim /opt/validator_sim
COPY contracts/deployed/baselines /opt/contracts/baselines
ENV PYTHONPATH=/opt/contract-tools:/opt
USER appuser
ENTRYPOINT ["python", "/opt/contracts/probe.py"]
