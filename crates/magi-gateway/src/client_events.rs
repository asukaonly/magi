//! Project runtime notifications onto the product protocol before publication.

use serde_json::{json, Map, Value};

use crate::notification_bridge::NotificationPayload;

fn identity(value: &Value) -> Option<&str> {
    value.as_str().filter(|text| !text.trim().is_empty())
}

fn chat_scope(row: &NotificationPayload) -> Option<()> {
    let same_owner = identity(&row.data["user_id"])? == row.user_id
        && identity(&row.data["session_id"])? == row.session_id;
    same_owner.then_some(())
}

fn message_fields(name: &str, row: &NotificationPayload) -> Option<&'static [&'static str]> {
    chat_scope(row)?;
    let message_id = identity(&row.data["message_id"])?;
    if name == "chat_memory_projected" {
        return Some(&["user_id", "session_id", "message_id"]);
    }
    let summary = &row.data["session_summary"];
    if !summary.is_null() && identity(&summary["session_id"])? != row.session_id {
        return None;
    }
    if name == "chat_message_hidden" {
        return Some(&["user_id", "session_id", "message_id", "session_summary"]);
    }
    let message = &row.data["message"];
    if identity(&message["message_id"])? != message_id {
        return None;
    }
    if let Some(turn_id) = row.turn_id.as_deref() {
        if identity(&message["turn_id"])? != turn_id {
            return None;
        }
    }
    Some(&[
        "user_id",
        "session_id",
        "message_id",
        "message",
        "session_summary",
    ])
}

fn turn_fields(name: &str, row: &NotificationPayload) -> Option<&'static [&'static str]> {
    chat_scope(row)?;
    if identity(&row.data["turn_id"])? != row.turn_id.as_deref()? {
        return None;
    }
    match name {
        "turn_ux_plan" => Some(&["user_id", "session_id", "turn_id", "ux_plan", "timestamp"]),
        "turn_execution_control" => Some(&[
            "user_id",
            "session_id",
            "turn_id",
            "run_id",
            "state",
            "can_cancel",
            "label",
            "timestamp",
        ]),
        "context_usage" => Some(&[
            "user_id",
            "session_id",
            "turn_id",
            "used_tokens",
            "window_size",
            "input_capacity",
            "threshold",
            "measurement",
            "model_provider",
            "model_id",
            "updated_at_ms",
            "timestamp",
        ]),
        "agent_response" => {
            identity(&row.data["message_id"])?;
            if !row.data["is_final"].as_bool()?
                || !matches!(
                    row.data["message_kind"].as_str()?,
                    "assistant_final" | "assistant_rhythm_segment"
                )
            {
                return None;
            }
            Some(&[
                "user_id",
                "session_id",
                "turn_id",
                "message_id",
                "message_kind",
                "content",
                "is_final",
                "timestamp",
                "attachments",
                "persona_id",
                "message_payload",
                "reply_to_message_id",
                "ux_plan",
                "trace_available",
            ])
        }
        "agent_response_chunk" => Some(&[
            "user_id",
            "session_id",
            "turn_id",
            "is_final",
            "seq",
            "timestamp",
            "persona_id",
        ]),
        _ => None,
    }
}

/// Unknown runtime channels and diagnostic details never become product events.
pub fn project(name: &str, payload: &NotificationPayload) -> Option<(String, Value)> {
    let fields: &[&str] = match name {
        "chat_message_upserted" | "chat_message_hidden" | "chat_memory_projected" => {
            message_fields(name, payload)?
        }
        "user_notification_added" => &["unread_count"],
        "control.ask.requested"
        | "control.ask.answered"
        | "control.permission.requested"
        | "control.permission.resolved"
        | "control.plan.updated"
        | "control.background.suspended"
        | "control.background.resumed" => &["session_id", "user_id", "request_id", "run_id"],
        "background_task_state_changed" => {
            return Some((
                "state.changed".into(),
                json!({"resource":"background-tasks"}),
            ))
        }
        "code_agent_delegation_event" | "code_agent_delegation_state" => {
            return Some(("state.changed".into(), json!({"resource":"messages"})))
        }
        _ => turn_fields(name, payload)?,
    };
    let source = payload.data.as_object()?;
    let mut data = Map::new();
    for field in fields {
        if let Some(value) = source.get(*field) {
            data.insert((*field).into(), value.clone());
        }
    }
    if name.starts_with("control.") {
        data.insert(
            "session_id".into(),
            Value::String(payload.session_id.clone()),
        );
    }
    if name == "agent_response_chunk" {
        let event = source.get("event")?.as_object()?;
        let kind = event.get("kind")?.as_str()?;
        if source.get("is_final")?.as_bool()? != (kind == "done")
            || source.get("seq")?.as_u64().is_none()
        {
            return None;
        }
        if !matches!(
            kind,
            "text_delta" | "text_flush" | "text_reset" | "status_update" | "error" | "done"
        ) {
            return None;
        }
        let preview: Map<String, Value> =
            ["kind", "text", "error_kind", "error_message", "step_label"]
                .into_iter()
                .filter_map(|key| event.get(key).map(|value| (key.into(), value.clone())))
                .collect();
        data.insert("event".into(), Value::Object(preview));
    }
    Some((name.into(), Value::Object(data)))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn payload(data: Value) -> NotificationPayload {
        NotificationPayload {
            channel: "internal".into(),
            user_id: "local_user".into(),
            session_id: "s".into(),
            turn_id: Some("t".into()),
            data,
        }
    }

    #[test]
    fn chat_event_identity_must_match_the_notification_record_and_content() {
        let fixtures: Value = serde_json::from_str(include_str!(
            "../../../contracts/api/frontend-events-examples.json"
        ))
        .unwrap();
        for (name, key, scoped_to_turn) in [
            ("chat_message_upserted", "upsert", false),
            ("chat_message_hidden", "hidden", false),
            ("chat_memory_projected", "memoryProjected", false),
            ("agent_response", "response", true),
            ("agent_response_chunk", "chunk", true),
            ("turn_execution_control", "control", true),
            ("turn_ux_plan", "presentation", true),
            ("context_usage", "usage", true),
        ] {
            let mut row = NotificationPayload {
                channel: name.into(),
                user_id: "fixture-user".into(),
                session_id: "fixture-session".into(),
                turn_id: scoped_to_turn.then(|| "fixture-turn".to_string()),
                data: fixtures[key].clone(),
            };
            assert_eq!(project(name, &row).unwrap().1, fixtures[key], "{name}");
            for field in ["user_id", "session_id"] {
                row.data[field] = json!("foreign");
                assert!(project(name, &row).is_none(), "{name} {field}");
                row.data = fixtures[key].clone();
            }
            if scoped_to_turn {
                row.turn_id = Some("older".into());
                assert!(project(name, &row).is_none(), "{name} turn");
                row.turn_id = None;
                assert!(project(name, &row).is_none(), "{name} missing turn");
            } else {
                row.data["message_id"] = json!(" ");
                assert!(project(name, &row).is_none(), "{name} message");
            }
        }
        let mut upsert = payload(fixtures["upsert"].clone());
        upsert.user_id = "fixture-user".into();
        upsert.session_id = "fixture-session".into();
        upsert.turn_id = None;
        upsert.data["message"]["message_id"] = json!("other");
        assert!(project("chat_message_upserted", &upsert).is_none());
        upsert.data = fixtures["upsert"].clone();
        upsert.data["session_summary"]["session_id"] = json!("other");
        assert!(project("chat_message_upserted", &upsert).is_none());
        assert!(project("chat_message_hidden", &upsert).is_none());
    }

    #[test]
    fn uncommitted_messages_and_inconsistent_previews_are_not_forwarded() {
        let mut response = payload(json!({
            "user_id":"local_user", "session_id":"s", "turn_id":"t", "message_id":"m",
            "content":"draft", "message_kind":"assistant_final", "is_final":false, "timestamp":1.0
        }));
        assert!(project("agent_response", &response).is_none());
        response.data["is_final"] = json!(true);
        response.data["message_kind"] = json!("assistant_interim");
        assert!(project("agent_response", &response).is_none());
        response.data["message_kind"] = json!("assistant_final");
        response.data["message_id"] = Value::Null;
        assert!(project("agent_response", &response).is_none());

        let mut preview = payload(json!({
            "user_id":"local_user", "session_id":"s", "turn_id":"t", "event":{"kind":"done"},
            "is_final":false, "seq":0, "timestamp":1.0
        }));
        assert!(project("agent_response_chunk", &preview).is_none());
        preview.data["is_final"] = json!(true);
        assert!(project("agent_response_chunk", &preview).is_some());
        preview.data["seq"] = json!(-1);
        assert!(project("agent_response_chunk", &preview).is_none());
    }

    #[test]
    fn projection_hint_exposes_only_the_matching_chat_identity() {
        let mut row = payload(json!({
            "user_id":"local_user", "session_id":"s", "message_id":"m",
            "content":"private", "items":["private"], "status":"ready"
        }));
        let (_, hint) = project("chat_memory_projected", &row).unwrap();
        assert_eq!(
            hint,
            json!({"user_id":"local_user","session_id":"s","message_id":"m"})
        );
        for key in ["session_id", "user_id", "message_id"] {
            let original = row.data[key].take();
            assert!(project("chat_memory_projected", &row).is_none());
            row.data[key] = original;
        }
        row.session_id = "other".into();
        assert!(project("chat_memory_projected", &row).is_none());
    }

    #[test]
    fn product_projection_excludes_runtime_channels_and_tool_arguments() {
        assert!(project("new_internal_channel", &payload(json!({"secret":1}))).is_none());
        assert!(project("execution_trace_update", &payload(json!({"trace":1}))).is_none());
        assert!(project(
            "agent_response_chunk",
            &payload(json!({
                "user_id":"local_user", "session_id":"s", "turn_id":"t", "seq":1, "is_final":false,
                "event":{"kind":"tool_call_args","text":"secret"}
            }))
        )
        .is_none());
        let (_, preview) = project("agent_response_chunk", &payload(json!({
            "user_id":"local_user", "session_id":"s", "turn_id":"t", "seq":1, "is_final":false,
            "event":{"kind":"text_delta","text":"Hello","tool_arguments":{"secret":1}}, "internal":1
        }))).unwrap();
        assert_eq!(
            preview,
            json!({
                "user_id":"local_user", "session_id":"s", "turn_id":"t", "seq":1, "is_final":false,
                "event":{"kind":"text_delta","text":"Hello"}
            })
        );
        let (_, question) = project(
            "control.ask.requested",
            &payload(json!({"request_id":"q","tool_arguments":{"secret":1}})),
        )
        .unwrap();
        assert_eq!(question, json!({"session_id":"s","request_id":"q"}));
    }
}
