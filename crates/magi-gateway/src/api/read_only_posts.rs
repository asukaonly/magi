const READ_ONLY_POSTS: &[&str] = &[
    "/api/messages/confirmation",
    "/api/config/embedding-preflight",
    "/api/config/test",
    "/api/config/privacy-filter/test",
    "/api/config/channels/telegram/test",
    "/api/llm/providers/catalog",
    "/api/llm/providers/discover-models",
    "/api/llm/providers/test",
    "/api/memory/l2/entities/changes/preview",
    "/api/memory/forget/source/preview",
    "/api/memory/history-imports/markdown/preview",
    "/api/timeline/context",
    "/api/timeline/find",
    "/api/mcp/resources/read",
    "/api/chat/preview",
    "/api/system-suggestions/check",
    "/api/plugins/install/registry/plan",
];

pub(super) fn is_read_only_post_path(path: &str) -> bool {
    if crate::ipc::is_long_read_post_path(path) || READ_ONLY_POSTS.contains(&path) {
        return true;
    }
    if let Some(rest) = path.strip_prefix("/api/memory/history-imports/importers/") {
        let mut segments = rest.split('/');
        return matches!(
            (segments.next(), segments.next(), segments.next(), segments.next()),
            (Some(plugin), Some(importer), Some("preview"), None)
                if !plugin.is_empty() && !importer.is_empty()
        );
    }
    path.strip_prefix("/api/memory/l2/episodes/")
        .and_then(|rest| rest.strip_suffix("/split-preview"))
        .is_some_and(|episode| !episode.is_empty() && !episode.contains('/'))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn query_routes_skip_mutation_hints() {
        for path in READ_ONLY_POSTS {
            assert!(is_read_only_post_path(path));
        }
        for path in [
            "/api/memory/search",
            "/api/memory/search/preview",
            "/api/timeline/discover",
            "/api/memory/history-imports/importers/plugin/importer/preview",
            "/api/memory/l2/episodes/id/split-preview",
        ] {
            assert!(is_read_only_post_path(path));
        }
        for path in [
            "/api/config/",
            "/api/messages/send",
            "/api/memory/manual-entries",
            "/api/memory/search/preview/delete",
            "/api/timeline/cover",
            "/api/memory/history-imports/importers/a/b/import",
            "/api/memory/history-imports/importers/a/b/c/preview",
            "/api/memory/l2/episodes/a/b/split-preview",
        ] {
            assert!(!is_read_only_post_path(path));
        }
    }
}
