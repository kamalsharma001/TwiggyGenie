class AgentError(Exception):
    category = "AGENT_ERROR"

class PolicyViolation(AgentError):
    category = "POLICY_VIOLATION"

class LLMTimeout(AgentError):
    category = "LLM_TIMEOUT"

class LLMRateLimited(AgentError):
    category = "LLM_RATE_LIMITED"

class LLMUnavailable(AgentError):
    category = "LLM_UNAVAILABLE"

class LLMQuotaExhausted(LLMRateLimited):
    """Waiting a minute will not help."""

class LLMBadReply(LLMUnavailable):
    """The service answered, but the model's reply cannot be used."""

class ToolUnavailable(AgentError):
    category = "MCP_UNAVAILABLE"
