# Bounded body-session protocol

The body provider owns its capabilities and local command authority. Talos supplies the client for the common `bounded-v1` protocol. Providers may implement it independently using any compatible runtime.

The transport is TCP with one UTF-8 JSON object per newline and a maximum message size of 65,536 bytes. Opening a session either yields an initial manifest or an error with a status such as `busy`. The manifest contains the unique session `entity_id`, `type: "manifest"`, `exchange: "bounded-v1"`, `kind`, `world_frame`, `clock`, and the provider-defined sensor and actuator descriptions. Each space includes its name, data type, shape, units, coordinate frame and optional bounds. A sensor also describes its sampling rate. Additional capability metadata can describe relations among command values.

## Identity and reconnects

Providers can include `body_id` in the manifest. This is the stable configured
body name, case sensitive, printable and nonempty, with no leading or trailing
whitespace. The same validation applies to the session identifier of a
named body. A reconnect may change `entity_id` while preserving `body_id`.
Deployment configuration must assign distinct names to distinct bodies.
Changing a name requires an explicit decision about any existing memory.

Legacy manifests may omit `body_id`. In that case `EntitySpec.body_id` is
`None`, the bounded client keeps the existing result shape, and there is no
persistent identity to infer from the session. An explicit JSON null or
invalid name fails manifest parsing. A provider can upgrade by adding just
the manifest field. Clients that ignore extra manifest fields continue to
use the existing exchange.

The client sends monotonically increasing integer `request_id` values starting at one, the session `entity_id`, and either `type: "observe"` or `type: "cmd"`. A command includes the named actuator values from the manifest. The provider enforces the actual local actuator constraints and returns a `type: "result"` with matching entity and request IDs.

If a result or its nested `before` sample echoes a body name, it must match
the manifest exactly. A nested session ID must also agree. Conflicts end the
session as uncertain. For named bodies, the client attaches both identities
to each returned observation, including `before`, even if the provider only
advertised its name at connection time.

## Observations

An observed result has `status: "ok"`, a named `observation` mapping, `capture_time` and `body_time` in seconds on the body clock. A command result also includes a `before` observation with its own capture and body times, actual `command_elapsed` seconds and a boolean `settled`. Captures are strictly increasing across a session. The post-command capture follows the immediate pre-command capture.

Sensor-only bodies may declare `actuators: []`. The client keeps the full
manifest in `describe()`, including sensor frames and any `time_basis`.
Named providers must send `capture_time` and `body_time` as finite JSON numbers.
Individual captures can carry two optional mappings alongside `observation`.
`sensor_times` gives per-sensor capture times on that body's clock.
`sensor_status` reports `present`, `quiet`, `missing`, `unavailable`, `stale`
or `invalid`. A provider can report an unavailable sensor without a reading.
The client filters all three mappings to declared sensor names. It passes
through the values for the recipient to validate and never fills in absent
measurements. The same rules apply to `before`. Message size limits apply
to the envelope on this connection. The body defines sensor dimensions
and rate independently of that limit.

An invalid command may return `status: "rejected"` and a reason. The session can continue. Uncertain results, lost ownership, stale data, timeouts and mismatched replies terminate the client session. The provider releases its lease and local motion authority expires. A command with uncertain execution is never automatically replayed.

Skala exposes this interface from its body runtime. The simulated and hardware implementations own their individual clocks, available capabilities, motion limits and actuator feedback. The simulator's world controls and operator state have a separate interface.
