# Bounded body-session protocol

The body provider owns its capabilities and local command authority. Talos supplies the client for the common `bounded-v1` protocol. Providers may implement it independently using any compatible runtime.

The transport is TCP with one UTF-8 JSON object per newline and a maximum message size of 65,536 bytes. Opening a session either yields an initial manifest or an error with a status such as `busy`. The manifest contains the unique session `entity_id`, `type: "manifest"`, `exchange: "bounded-v1"`, `kind`, `world_frame`, `clock`, and the provider-defined sensor and actuator descriptions. Each space includes its name, data type, shape, units, coordinate frame and optional bounds. A sensor also describes its sampling rate. Additional capability metadata can describe relations among command values.

The client sends monotonically increasing integer `request_id` values starting at one, the session `entity_id`, and either `type: "observe"` or `type: "cmd"`. A command includes the named actuator values from the manifest. The provider enforces the actual local actuator constraints and returns a `type: "result"` with matching entity and request IDs.

An observed result has `status: "ok"`, a named `observation` mapping, `capture_time` and `body_time` in seconds on the body clock. A command result also includes a `before` observation with its own capture and body times, actual `command_elapsed` seconds and a boolean `settled`. Captures are strictly increasing across a session. The post-command capture follows the immediate pre-command capture.

An invalid command may return `status: "rejected"` and a reason; the session can continue. Uncertain results, lost ownership, stale data, timeouts and mismatched replies terminate the client session. The provider releases its lease and local motion authority expires. A command with uncertain execution is never automatically replayed.

Skala exposes this interface from its body runtime. The simulated and hardware implementations own their individual clocks, available capabilities, motion limits and actuator feedback. The simulator's world controls and operator state have a separate interface.
