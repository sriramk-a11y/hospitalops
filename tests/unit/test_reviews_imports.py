"""Approving a report must not be able to reach a model."""

import subprocess
import sys


def test_the_reviews_package_loads_no_model_code() -> None:
    # A new process, because other tests have already imported the model code here.
    code = (
        "import sys, hospitalops.reviews.decisions\n"
        "bad = [m for m in sys.modules if m.split('.')[0] in ('openai', 'langchain_openai')"
        " or m == 'hospitalops.graph.llm']\n"
        "sys.exit(f'loaded {bad}' if bad else 0)"
    )
    done = subprocess.run(  # noqa: S603 - our own fixed code
        [sys.executable, "-c", code], capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr
