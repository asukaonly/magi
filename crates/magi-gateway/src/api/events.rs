use std::convert::Infallible;
use std::sync::Arc;
use std::time::Duration;

use axum::{
    extract::{Query, State},
    http::{HeaderMap, StatusCode},
    response::{
        sse::{Event, KeepAlive, Sse},
        IntoResponse, Response,
    },
};
use futures_util::stream;
use tokio::sync::broadcast::error::RecvError;

use super::{security::SESSION_TOKEN_HEADER, state::ApiState};

// WebKit may hold the last chunk of a burst until the next network write.
// Wait for a quiet interval so the comment is sent separately from the reply.
const CHAT_BURST_IDLE: Duration = Duration::from_millis(16);

#[derive(PartialEq, Eq)]
enum StreamPhase {
    Live,
    FlushOnIdle,
    Finished,
}

#[derive(Default, serde::Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum EventScope {
    #[default]
    Product,
    Diagnostics,
}

#[derive(Default, serde::Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EventQuery {
    #[serde(default)]
    scope: EventScope,
}

pub async fn subscribe(State(state): State<ApiState>, Query(query): Query<EventQuery>, headers: HeaderMap) -> Response {
    let after = headers
        .get("last-event-id")
        .and_then(|value| value.to_str().ok());
    if after.is_some_and(|id| id.len() > 100) {
        return StatusCode::BAD_REQUEST.into_response();
    }
    let (hub, product) = match query.scope {
        EventScope::Product => (Arc::clone(&state.events), true),
        EventScope::Diagnostics => (state.events.diagnostics(), false),
    };
    let Some(subscription) = hub.subscribe(after) else {
        return StatusCode::TOO_MANY_REQUESTS.into_response();
    };
    let token = headers
        .get(SESSION_TOKEN_HEADER)
        .and_then(|value| value.to_str().ok())
        .unwrap_or_default()
        .to_owned();
    let auth = Arc::clone(&state.security.auth);
    let stream = stream::unfold(
        (subscription, StreamPhase::Live),
        move |(mut subscription, mut phase)| {
            let auth = Arc::clone(&auth);
            let token = token.clone();
            let hub = Arc::clone(&hub);
            async move {
                if phase == StreamPhase::Finished {
                    return None;
                }
                loop {
                    // Long-lived connections lose authorization when their device or session expires.
                    auth.authenticate(&token)?;
                    if let Some(event) = subscription.replay.pop_front() {
                        if product && matches!(
                            event.envelope.event_type.as_str(),
                            "agent_response" | "chat_message_upserted" | "chat_memory_projected"
                        ) {
                            phase = StreamPhase::FlushOnIdle;
                        }
                        let frame = Event::default()
                            .event("magi")
                            .id(&event.envelope.event_id)
                            .data(&event.json);
                        return Some((Ok::<_, Infallible>(frame), (subscription, phase)));
                    }
                    let wait = if phase == StreamPhase::FlushOnIdle {
                        CHAT_BURST_IDLE
                    } else {
                        Duration::from_secs(2)
                    };
                    match tokio::time::timeout(wait, subscription.receiver.recv()).await {
                        Ok(Ok(event)) => subscription.replay.push_back(event),
                        Ok(Err(RecvError::Lagged(_))) => {
                            // Tell the client to rebuild its snapshot, then release the congested stream.
                            let event = hub.resync_hint("subscriber_lagged");
                            let frame = Event::default()
                                .event("magi")
                                .id(&event.envelope.event_id)
                                .data(&event.json);
                            return Some((Ok(frame), (subscription, StreamPhase::Finished)));
                        }
                        Ok(Err(RecvError::Closed)) => return None,
                        Err(_) if phase == StreamPhase::FlushOnIdle => {
                            let comment = Event::default().comment("flush");
                            return Some((Ok(comment), (subscription, StreamPhase::Live)));
                        }
                        Err(_) => {}
                    }
                }
            }
        },
    );
    let mut response = Sse::new(stream)
        .keep_alive(KeepAlive::new().interval(Duration::from_secs(15)))
        .into_response();
    response
        .headers_mut()
        .insert("x-accel-buffering", "no".parse().unwrap());
    response
}
