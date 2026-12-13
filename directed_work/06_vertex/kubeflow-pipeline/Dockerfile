FROM public.ecr.aws/lambda/python:3.14

COPY pyproject.toml uv.lock ./
RUN pip install --no-cache-dir uv && uv export --frozen --no-dev -o requirements.txt \
    && pip install --no-cache-dir -r requirements.txt

COPY pipeline/ ${LAMBDA_TASK_ROOT}/