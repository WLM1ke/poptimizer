from poptimizer.core import consts, domain


class DataState(domain.Entity):
    app_version: str = consts.__version__
    data_day: domain.Day = consts.START_DAY
    ready_day: domain.Day = consts.START_DAY
    outdated: bool = True
