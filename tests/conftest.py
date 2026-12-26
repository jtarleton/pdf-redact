"""`--shard 1/3` runs every third test, so slow files can be split up."""


def pytest_addoption(parser):
    parser.addoption("--shard", default="1/1")


def pytest_collection_modifyitems(config, items):
    index, total = map(int, config.getoption("--shard").split("/"))
    items[:] = items[index - 1 :: total]
