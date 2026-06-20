# n8n Custom Nodes for Fleet Manager - Implementation Plan

## Overview
Build TypeScript custom n8n nodes that connect to the `fleet_manager` FastAPI backend. Then create full-stack integration tests with a real n8n instance.

---

## Part 1: Custom n8n Nodes Package

### 1.1 Package Structure

```
n8n-nodes-fleet-manager/
├── package.json              # name: n8n-nodes-fleet-manager, n8nNodesApiVersion: 1
├── tsconfig.json            # commonjs, ES2019
├── credentials/
│   └── FleetManagerApi.credentials.ts
├── nodes/
│   ├── FleetManagerAction.node.ts
│   ├── FleetManagerAccount.node.ts
│   ├── FleetManagerFleetStatus.node.ts
│   ├── FleetManagerHealth.node.ts
│   ├── FleetManagerProxy.node.ts
│   └── FleetManagerCredential.node.ts
└── README.md
```

### 1.2 Credentials (`FleetManagerApi.credentials.ts`)

```ts
{
  name: 'fleetManagerApi',
  displayName: 'Fleet Manager API',
  properties: [
    { name: 'apiKey', type: 'string', typeOptions: { password: true }, required: true, default: '' },
    { name: 'baseUrl', type: 'string', default: 'http://localhost:8000', required: true },
  ],
  authenticate: {
    type: 'generic',
    properties: { headers: { 'X-API-Key': '={{$credentials.apiKey}}' } }
  },
  test: { request: { baseURL: '={{$credentials.baseUrl}}', url: '/v1/fleet/status' } }
}
```

### 1.3 Node Mapping

| Node | Style | Endpoint | Description |
|------|-------|----------|-------------|
| `FleetManagerAction` | Programmatic | `POST /v1/action` | Submit Telegram actions (send_message, join_group, react, etc.) |
| `FleetManagerAccount` | Programmatic | `/v1/accounts/*` | Get/reassign/activate/unban accounts |
| `FleetManagerFleetStatus` | Declarative | `GET /v1/fleet/status` | Fleet-wide account counts |
| `FleetManagerHealth` | Declarative | `GET /health` | Health probe (PostgreSQL/Redis) |
| `FleetManagerProxy` | Declarative | `POST /v1/proxies` | Add proxy to reserve pool |
| `FleetManagerCredential` | Declarative | `POST /v1/api-credentials` | Register Telegram API credentials |

### 1.4 FleetManagerAction Node Properties

```ts
properties: [
  { displayName: 'Resource', name: 'resource', type: 'options', noDataExpression: true,
    options: [{ name: 'Action', value: 'action' }], default: 'action' },
  { displayName: 'Operation', name: 'operation', type: 'options', noDataExpression: true,
    displayOptions: { show: { resource: ['action'] } },
    options: [
      { name: 'Send Message', value: 'send_message', action: 'Send a message' },
      { name: 'Join Group', value: 'join_group', action: 'Join a group via invite link' },
      { name: 'React', value: 'react', action: 'React to a message' },
      { name: 'Resolve Username', value: 'resolve_username', action: 'Resolve username to peer ID' },
      { name: 'Invite to Group', value: 'invite_to_group', action: 'Invite user to group' },
    ], default: 'send_message' },
  { displayName: 'Account ID', name: 'accountId', type: 'number', default: 0 },
  // send_message
  { displayName: 'Peer ID', name: 'peerId', type: 'number',
    displayOptions: { show: { operation: ['send_message'] } }, default: 0 },
  { displayName: 'Message Text', name: 'text', type: 'string',
    displayOptions: { show: { operation: ['send_message'] } }, default: '' },
  { displayName: 'Reply To Message ID', name: 'replyToMessageId', type: 'number',
    displayOptions: { show: { operation: ['send_message'] } }, default: 0 },
  // join_group
  { displayName: 'Invite Link', name: 'inviteLink', type: 'string',
    displayOptions: { show: { operation: ['join_group'] } }, default: '' },
  // react
  { displayName: 'Peer ID', name: 'peerId', type: 'number',
    displayOptions: { show: { operation: ['react'] } }, default: 0 },
  { displayName: 'Message ID', name: 'messageId', type: 'number',
    displayOptions: { show: { operation: ['react'] } }, default: 0 },
  { displayName: 'Reaction', name: 'reaction', type: 'string',
    displayOptions: { show: { operation: ['react'] } }, default: '👍' },
  // resolve_username
  { displayName: 'Username', name: 'username', type: 'string',
    displayOptions: { show: { operation: ['resolve_username'] } }, default: '' },
  // invite_to_group
  { displayName: 'Group Username', name: 'groupUsername', type: 'string',
    displayOptions: { show: { operation: ['invite_to_group'] } }, default: '' },
  { displayName: 'User Peer ID', name: 'userPeerId', type: 'number',
    displayOptions: { show: { operation: ['invite_to_group'] } }, default: 0 },
  { displayName: 'Webhook URL', name: 'webhookUrl', type: 'string', default: '',
    description: 'n8n webhook to receive async result' },
  { displayName: 'Priority', name: 'priority', type: 'number', default: 5,
    description: '1-10, lower = higher priority' },
]
```

### 1.5 Key Implementation Rules (per n8n-node-dev skill)

- `default` required on **every** property (even `''` or `0`)
- Pass loop `i` to `getNodeParameter` — not `0`
- Set `pairedItem` via `constructExecutionMetaData`
- Use `NodeApiError` for API failures
- `n8n-workflow` as **peerDependency only** — no bundling

### 1.6 package.json

```json
{
  "name": "n8n-nodes-fleet-manager",
  "version": "1.0.0",
  "keywords": ["n8n-community-node-package"],
  "license": "MIT",
  "main": "index.js",
  "files": ["dist"],
  "n8n": {
    "n8nNodesApiVersion": 1,
    "nodes": ["dist/nodes/*.js"],
    "credentials": ["dist/credentials/*.js"]
  },
  "peerDependencies": { "n8n-workflow": "*" },
  "scripts": {
    "build": "tsc",
    "dev": "npm run build && npm link"
  }
}
```

---

## Part 2: Integration Tests

### 2.1 Test Infrastructure

- Docker Compose: `fleet_manager` + PostgreSQL + Redis + n8n
- Environment: `.env.test`
- Test webhook: n8n workflow receives fleet webhooks

### 2.2 Test Categories

**Integration Tests** (full stack with real n8n):
- `test_action_submit_and_webhook.py` - Submit action → verify webhook received by n8n workflow
- `test_account_lifecycle.py` - Create → get → update → reactivate
- `test_fleet_status.py` - Status reflects account changes
- `test_health_probe.py` - Health returns correct DB/Redis status

**Webhook Event Tests**:
- `test_task_complete_webhook.py` - Verify task_complete event fires
- `test_task_failed_webhook.py` - Verify task_failed event fires
- `test_ban_alert_webhook.py` - Verify ban_alert event fires

### 2.3 Test Flow with n8n

1. Start `fleet_manager` API on port 8000
2. Start n8n instance on port 5678
3. Import test workflow in n8n (webhook trigger node)
4. Run pytest integration tests
5. Verify n8n workflow receives expected payloads

### 2.4 Example: test_action_submit_and_webhook.py

```python
async def test_send_message_triggers_webhook(fleet_client, n8n_webhook_url):
    response = await fleet_client.post("/v1/action", json={
        "account_id": 1,
        "action": "send_message",
        "payload": {"peer_id": 123, "text": "Hello"},
        "webhook_url": n8n_webhook_url,
    })
    assert response.status_code == 202
    # Wait for n8n to receive webhook (poll or wait for execution)
    execution = await wait_for_n8n_execution(webhook_id)
    assert execution.status == "success"
```

---

## Part 3: Development Steps

1. Initialize `n8n-nodes-fleet-manager/` with `npm create @n8n/node@latest`
2. Build credentials type
3. Build nodes in order: Health → FleetStatus → Proxy → Credential → Account → Action
4. Local dev: `npm link` into n8n
5. Write integration tests with live n8n
6. Test end-to-end: submit action → verify n8n workflow triggers

---

## Notes

- No icon (per user: empty)
- Version: 1 (per user: v1)
- Local dev only (per user)
- Real n8n instance required for integration tests