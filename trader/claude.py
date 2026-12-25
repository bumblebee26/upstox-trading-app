"""One Claude call with no tools, for the pools' plan, the fortnightly lessons and the stories."""
import os
import subprocess


def run_claude(prompt, timeout, model="sonnet"):
    """Claude's answer as text (it can only read the prompt and answer)."""
    env = dict(os.environ)
    env.pop("ANTHROPIC_API_KEY", None)  # bill the subscription, never an API key
    out = subprocess.run(["claude", "-p", prompt, "--model", model, "--tools", ""], capture_output=True,
                         text=True, timeout=timeout, check=False, env=env)
    if out.returncode:  # say why (e.g. "You've hit your 5-hour limit · resets 7:40am (UTC)"), for the logs and alerts
        why = ((out.stdout or "").strip() or (out.stderr or "").strip() or f"exit code {out.returncode}").splitlines()[0]
        raise RuntimeError(f"Claude stopped: {why[:200]}")
    return out.stdout
