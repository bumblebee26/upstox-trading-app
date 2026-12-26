"""One Claude call with no tools, for the pools' plan, the fortnightly lessons and the stories."""
import os
import subprocess


def run_claude(prompt, timeout, model="sonnet"):
    """Claude's answer as text (it can only read the prompt and answer)."""
    env = dict(os.environ)
    env.pop("ANTHROPIC_API_KEY", None)  # bill the subscription, never an API key
    # The prompt goes in on standard input: Linux caps one command argument at 128 KB (the first lessons run, 26 Dec).
    out = subprocess.run(["claude", "-p", "--model", model, "--tools", ""], input=prompt, capture_output=True,
                         text=True, timeout=timeout, check=False, env=env)
    if out.returncode:  # say why (e.g. "You've hit your 5-hour limit · resets 7:40am (UTC)"), for the logs and alerts
        why = ((out.stdout or "").strip() or (out.stderr or "").strip() or f"exit code {out.returncode}").splitlines()[0]
        raise RuntimeError(f"Claude stopped: {why[:200]}")
    return out.stdout
