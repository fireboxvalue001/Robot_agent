"""Offline transport for exercising document AI routes without using real credentials."""
import json


def reply(connection, profile, messages):
    from tests.test_agent_harness import decision_for
    packet = json.loads(messages[1]['content'])
    if isinstance(packet, list):
        answer = {row['id']: None for row in packet}
    elif 'decision_contract' in packet:
        answer = decision_for(messages)
    else:
        answer = {key: dict(prior=step['locked_prior'], inputs=[], conditions=[], links=[],
                            outputs=[0] if step['locked_output'] else [])
                  for key, step in packet.items()}
    return dict(model=profile['model'], choices=[dict(message=dict(content=json.dumps(answer)))])


if __name__ == '__main__':
    import uvicorn
    from backend.agent_harness import models
    models.chat = reply
    uvicorn.run('backend.server:app', port=0)
