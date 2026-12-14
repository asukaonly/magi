"""Synchronous ONNX encoding helpers for local embeddings."""

from __future__ import annotations

from typing import Any


class LocalEmbeddingEncodingMixin:
    """Encode texts using the loaded tokenizer and ONNX session."""

    _MAX_ENCODE_BATCH = 64

    def _encode_sync(self, texts: list[str], session: Any, tokenizer: Any) -> list[list[float]]:
        """Synchronous batch encode, expected to run in a thread pool."""
        if not texts:
            return []
        if len(texts) <= self._MAX_ENCODE_BATCH:
            return self._encode_sub_batch(texts, session, tokenizer)

        all_vectors: list[list[float]] = []
        for start in range(0, len(texts), self._MAX_ENCODE_BATCH):
            sub = texts[start : start + self._MAX_ENCODE_BATCH]
            all_vectors.extend(self._encode_sub_batch(sub, session, tokenizer))
        return all_vectors

    def _encode_sub_batch(self, texts: list[str], session: Any, tokenizer: Any) -> list[list[float]]:
        """Encode a single sub-batch of texts through ONNX."""
        import numpy as np

        if session is None or tokenizer is None:
            return []

        self._prepare_tokenizer(tokenizer)
        input_ids, attention_mask = self._encoded_inputs(np, tokenizer, texts)
        feeds = self._onnx_feeds(np, session, input_ids, attention_mask)
        outputs = session.run([session.get_outputs()[0].name], feeds)
        embeddings = self._pool_hidden_states(np, outputs[0], attention_mask)
        if self._normalize:
            embeddings = self._normalize_embeddings(np, embeddings)
        return embeddings.tolist()

    def _prepare_tokenizer(self, tokenizer: Any) -> None:
        if self._pooling == "last_token":
            tokenizer.enable_padding(direction="left")
        else:
            tokenizer.enable_padding(direction="right")
        tokenizer.enable_truncation(
            max_length=self._model_config.get("max_position_embeddings", 512)
        )

    def _encoded_inputs(
        self,
        np: Any,
        tokenizer: Any,
        texts: list[str],
    ) -> tuple[Any, Any]:
        encodings = tokenizer.encode_batch(texts)
        return (
            np.array([e.ids for e in encodings], dtype=np.int64),
            np.array([e.attention_mask for e in encodings], dtype=np.int64),
        )

    def _onnx_feeds(
        self,
        np: Any,
        session: Any,
        input_ids: Any,
        attention_mask: Any,
    ) -> dict[str, Any]:
        inputs = {inp.name: inp for inp in session.get_inputs()}
        feeds: dict[str, Any] = {
            "input_ids": input_ids,
            "attention_mask": attention_mask,
        }
        if "token_type_ids" in inputs:
            feeds["token_type_ids"] = np.zeros_like(input_ids)
        if "position_ids" in inputs:
            batch_size, seq_len = input_ids.shape
            feeds["position_ids"] = np.broadcast_to(
                np.arange(seq_len, dtype=np.int64)[np.newaxis, :],
                (batch_size, seq_len),
            ).copy()
        # The graph's cache precision can differ from its weight precision.
        caches: dict[str, Any] = {}
        for name, node in inputs.items():
            if name.startswith("past_key_values."):
                if node.type not in caches:
                    caches[node.type] = self._empty_kv_cache(np, input_ids.shape[0], node.type)
                feeds[name] = caches[node.type]
        return feeds

    def _empty_kv_cache(self, np: Any, batch_size: int, input_type: str) -> Any:
        dtype = {"tensor(float16)": np.float16, "tensor(float)": np.float32}.get(input_type)
        if dtype is None:
            raise ValueError(f"Unsupported ONNX embedding cache type: {input_type}")
        num_kv_heads = int(self._model_config.get("num_key_value_heads", 8))
        head_dim = int(self._model_config.get("head_dim", 128))
        return np.zeros((batch_size, num_kv_heads, 0, head_dim), dtype=dtype)

    def _pool_hidden_states(self, np: Any, hidden_states: Any, attention_mask: Any) -> Any:
        if self._pooling == "cls":
            return hidden_states[:, 0, :]
        if self._pooling == "last_token":
            token_positions = np.arange(attention_mask.shape[1])
            last_token_indices = np.where(attention_mask != 0, token_positions, -1).max(axis=1)
            return hidden_states[
                np.arange(hidden_states.shape[0]), last_token_indices, :
            ]
        mask = attention_mask[:, :, np.newaxis].astype(np.float32)
        sum_hidden = (hidden_states * mask).sum(axis=1)
        sum_mask = mask.sum(axis=1)
        sum_mask = np.maximum(sum_mask, 1e-9)
        return sum_hidden / sum_mask

    @staticmethod
    def _normalize_embeddings(np: Any, embeddings: Any) -> Any:
        norms = np.linalg.norm(embeddings, axis=1, keepdims=True)
        norms = np.maximum(norms, 1e-12)
        return embeddings / norms


__all__ = ["LocalEmbeddingEncodingMixin"]
