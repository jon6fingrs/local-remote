# Your remote automations

Put the automations that react to the remote here, so they are versioned
together with the receiver setup. Typically:

- `remote_short_press.yaml`: the big `choose` on
  `trigger.to_state.attributes.button` (power, inputs, Kodi navigation, ...).
- `remote_long_press.yaml`: held-button behaviour.

Export one from HA: Settings > Automations > (automation) > ⋮ > Edit in YAML,
then copy it into a file here.

Before committing, check that no file holds a token or password.
Use `!secret` for those.
