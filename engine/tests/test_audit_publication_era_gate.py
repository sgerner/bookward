import base64
import importlib.util
from pathlib import Path

import numpy as np
import pytest

from afterword_engine.embeddings import content_hash
from afterword_engine.scoring import document

spec = importlib.util.spec_from_file_location('era_gate_audit', Path(__file__).parents[1] / 'scripts/audit_publication_era_gate.py')
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


def capture():
    read = {'id': 1, 'title': 'Read', 'author': 'One', 'rating': 4, 'read_at': '2024-01-01'}
    candidate = {'id': 2, 'title': 'Candidate', 'author': 'Two', 'status': 'new',
                 'source_id': 7, 'quality_status': 'accepted'}
    vector = np.array([1., 0.], dtype=np.float32)
    embeddings = [{'entity_type': kind, 'entity_id': item['id'], 'backend': 'test', 'model': 'test',
                   'vector': base64.b64encode(vector.tobytes()).decode(), 'dimensions': 2,
                   'content_hash': content_hash(document(item))}
                  for kind, item in [('read', read), ('candidate', candidate)]]
    return {'reads': [read], 'candidates': [candidate], 'sources': [{'id': 7, 'enabled': 1}],
            'settings': {'embedding_backend': 'test', 'embedding_model': 'test'}, 'embeddings': embeddings}


def test_private_audit_keeps_unknown_year_neutral_and_emits_aggregates():
    result = audit.audit(capture(), {})
    assert result['rated_reads'] == result['eligible_candidates'] == 1
    assert result['verified_read_years'] == result['verified_candidate_years'] == 0
    assert result['changed_candidate_scores'] == result['maximum_absolute_score_change'] == 0
    assert 'Candidate' not in str(result)
    assert 'Read' not in str(result)


def test_private_audit_rejects_vectors_for_different_scoring_documents():
    data = capture()
    data['reads'][0]['title'] = 'Changed after embedding'
    with pytest.raises(ValueError, match='captured scoring document'):
        audit.audit(data, {})


def test_private_audit_matches_live_read_identity_sequel_coauthor_and_metadata_gates():
    from afterword_engine.identity import read_metadata_identity_hash

    reads = [
        {'id': 1, 'title': 'The Dark Tower: The Gunslinger', 'author': 'Stephen King', 'rating': 5},
        {
            'id': 2,
            'title': 'This Is How You Lose the Time War',
            'author': 'Amal El-Mohtar',
            'additional_authors': 'Max Gladstone',
            'rating': 4,
        },
        {'id': 3, 'title': 'Northern Lights', 'author': 'Philip Pullman', 'rating': 0, 'isbn': '9781407130221'},
    ]
    candidates = [
        {
            'id': 10,
            'title': 'The Dark Tower: The Drawing of the Three',
            'author': 'Stephen King',
            'status': 'new',
            'source_id': 7,
            'quality_status': 'accepted',
        },
        {
            'id': 11,
            'title': 'This Is How You Lose the Time War',
            'author': 'Max Gladstone',
            'status': 'new',
            'source_id': 7,
            'quality_status': 'accepted',
        },
        {
            'id': 12,
            'title': 'The Golden Compass',
            'author': 'Philip Pullman',
            'status': 'new',
            'source_id': 7,
        },
        {
            'id': 13,
            'title': 'Deferred Era Candidate',
            'author': 'Another Author',
            'status': 'maybe_later',
            'source_id': 7,
            'quality_status': 'accepted',
        },
    ]
    vector = np.array([1., 0.], dtype=np.float32)
    embeddings = [
        {
            'entity_type': kind,
            'entity_id': item['id'],
            'backend': 'test',
            'model': 'test',
            'vector': base64.b64encode(vector.tobytes()).decode(),
            'dimensions': 2,
            'content_hash': content_hash(document(item)),
        }
        for kind, items in (('read', reads[:2]), ('candidate', [candidates[0], candidates[3]]))
        for item in items
    ]
    data = {
        'reads': reads,
        'read_metadata': [
            {
                'read_id': 3,
                'verified_work_id': '/works/OL111W',
                'identity_provider': 'openlibrary',
                'identity_provider_id': '/works/OL111W',
                'identity_hash': read_metadata_identity_hash(reads[2]),
            }
        ],
        'candidates': candidates,
        'candidate_quality': [
            {
                'candidate_id': 12,
                'quality_status': 'accepted',
                'provider': 'openlibrary',
                'work_id': '/works/OL111W',
            }
        ],
        'sources': [{'id': 7, 'enabled': 1}],
        'settings': {'embedding_backend': 'test', 'embedding_model': 'test'},
        'embeddings': embeddings,
    }
    result = audit.audit(data, {})
    assert result['rated_reads'] == 2
    assert result['eligible_candidates'] == 2
