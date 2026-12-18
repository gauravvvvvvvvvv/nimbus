# Muse as planner, laptop setup (no model key)

1. Save `muse_agent.py` somewhere simple, e.g. `C:\Users\Harry\freefall\`.
2. Create/edit `%USERPROFILE%\.config\freefall\config.toml`:

       provider = "openai-compatible:muse"
       decider = "local"

       [base_urls]
       openai-compatible = "http://127.0.0.1:8795/v1"

3. Close the Freefall brain window and the Freefall window (old brain
   still points at OpenRouter).
4. Run the agent in a terminal and leave it open:

       "C:\Program Files\Freefall\brain\python\python.exe" C:\Users\Harry\freefall\muse_agent.py

   Windows Firewall may ask about Python: allow on Private networks
   only. That is what lets Muse reach it over your Tailscale, and
   nothing on the public internet can.
5. Tell Muse it is running. Muse connects over Tailscale, starts a
   dry-run task, you approve the session in the agent terminal (y),
   Muse sees the frame and replies with command lines.
6. Acting modes stay off until you restart the agent with e.g.
   `FREEFALL_ALLOWED_MODES=observe,dry-run,guide,background`.
