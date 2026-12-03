"""Print a Claude config JSON file with MCP server secrets replaced by "REDACTED".

usage: redact.py settings PATH   -> the whole settings.json, redacted
       redact.py mcp PATH        -> only {"mcpServers": ...} from ~/.claude.json, redacted

MCP server `env` and `headers` values often hold API tokens; their keys are kept so a
restore shows what to fill back in. Project-level mcpServers in ~/.claude.json are
included too, keyed by project path.
"""
import json
import sys


def redact_servers(servers):
    out = {}
    for name, cfg in (servers or {}).items():
        cfg = dict(cfg)
        for key in ('env', 'headers'):
            if isinstance(cfg.get(key), dict):
                cfg[key] = {k: 'REDACTED' for k in cfg[key]}
        out[name] = cfg
    return out


def redact_settings(data):
    data = dict(data)
    if 'mcpServers' in data:
        data['mcpServers'] = redact_servers(data['mcpServers'])
    if isinstance(data.get('env'), dict):
        data['env'] = {k: 'REDACTED' for k in data['env']}
    return data


def mcp_only(data):
    out = {'mcpServers': redact_servers(data.get('mcpServers'))}
    projects = {p: redact_servers(v.get('mcpServers'))
                for p, v in (data.get('projects') or {}).items() if v.get('mcpServers')}
    if projects:
        out['projectMcpServers'] = projects
    return out


def main(argv):
    if len(argv) != 3 or argv[1] not in ('settings', 'mcp'):
        sys.exit(__doc__)
    with open(argv[2]) as f:
        data = json.load(f)
    out = redact_settings(data) if argv[1] == 'settings' else mcp_only(data)
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main(sys.argv)
