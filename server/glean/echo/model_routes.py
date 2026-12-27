"""Use the same ordered model identifiers as meeting reports, scoped to Echo."""


def echo_models(config):
    default = getattr(config, "llm_model", None)
    backup = getattr(config, "llm_report_model", None) or default
    preferred = getattr(config, "llm_report_preferred_model", None) or backup
    return tuple(dict.fromkeys((preferred, backup))) if backup else (preferred,)


def route_key(config):
    models = echo_models(config)
    return models if len(models) > 1 else models[0]
