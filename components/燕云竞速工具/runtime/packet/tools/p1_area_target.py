"""Resolve AreaMessage targets only from explicit entity identity fields."""
import hashlib


def resolve_target(msg, guid_actors):
    if msg.id:
        return hashlib.sha256(msg.id).hexdigest()[:16], 'area-message-id'
    if msg.HasField('guid'):
        actor = guid_actors.get(msg.guid)
        if actor:
            return actor, 'bound-entity-guid'
    return None, None
