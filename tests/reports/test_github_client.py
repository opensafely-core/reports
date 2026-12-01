import json

import pytest
import requests

from reports.github_client import GithubClient, GithubException

from ..conftest import remove_cache_file_if_exists


def test_get_sends_headers_and_query_parameters(httpretty):
    httpretty.register_uri(
        httpretty.GET,
        "https://api.github.com/repos/opensafely/test/contents?ref=main",
        status=200,
        body="response",
    )

    client = GithubClient(use_cache=False, token="test-token")
    response = client.get(
        ["repos", "opensafely", "test", "contents"],
        client.headers,
        ref="main",
    )

    assert response.status_code == 200
    assert response.text == "response"
    assert (
        httpretty.last_request().headers["Accept"] == "application/vnd.github.v3+json"
    )
    assert httpretty.last_request().headers["Authorization"] == "token test-token"
    assert httpretty.last_request().querystring == {"ref": ["main"]}


def test_get_returns_error_response(httpretty):
    httpretty.register_uri(
        httpretty.GET,
        "https://api.github.com/repos/opensafely/missing",
        status=404,
        body=json.dumps({"message": "Not Found"}),
    )

    client = GithubClient(use_cache=False)
    response = client.get(
        ["repos", "opensafely", "missing"],
        client.headers,
    )

    assert response.status_code == 404
    assert response.json()["message"] == "Not Found"


def test_get_json_returns_decoded_response(httpretty):
    httpretty.register_uri(
        httpretty.GET,
        "https://api.github.com/repos/opensafely/test",
        status=200,
        body=json.dumps({"name": "test"}),
    )

    client = GithubClient(use_cache=False)

    assert client.get_json(["repos", "opensafely", "test"]) == {"name": "test"}


def test_get_json_raises_for_rate_limit(httpretty):
    httpretty.register_uri(
        httpretty.GET,
        "https://api.github.com/repos/opensafely/test",
        status=403,
        body=json.dumps({"message": "API rate limit exceeded"}),
    )

    client = GithubClient(use_cache=False)

    with pytest.raises(GithubException, match="API rate limit exceeded"):
        client.get_json(["repos", "opensafely", "test"])


def test_get_json_raises_for_unexpected_http_error(httpretty):
    httpretty.register_uri(
        httpretty.GET,
        "https://api.github.com/repos/opensafely/test",
        status=500,
        body=json.dumps({"message": "Server error"}),
    )

    client = GithubClient(use_cache=False)

    with pytest.raises(requests.HTTPError):
        client.get_json(["repos", "opensafely", "test"])


def test_get_repo(httpretty):
    httpretty.register_uri(
        httpretty.GET,
        "https://api.github.com/repos/opensafely/test",
        status=200,
        body=json.dumps({"description": "A test repository"}),
    )

    client = GithubClient(use_cache=False)
    repo = client.get_repo("opensafely", "test")

    assert repo.owner == "opensafely"
    assert repo.name == "test"
    assert repo.about == "A test repository"


def test_get_repo_not_found(httpretty):
    httpretty.register_uri(
        httpretty.GET,
        "https://api.github.com/repos/opensafely/missing",
        status=404,
        body=json.dumps({"message": "Not Found"}),
    )

    client = GithubClient(use_cache=False)

    with pytest.raises(GithubException, match="Not Found"):
        client.get_repo("opensafely", "missing")


def test_client_without_token(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    client = GithubClient(use_cache=False)

    assert "Authorization" not in client.headers


@pytest.mark.parametrize("use_cache", [True, False])
def test_get_repo_with_cache(httpretty, use_cache):

    client = GithubClient(use_cache=use_cache)

    # set up mock request with valid response and call it
    httpretty.register_uri(
        httpretty.GET,
        "https://api.github.com/repos/test/test-cache",
        status=200,
        body=json.dumps({"name": "foo", "description": ""}),
    )
    client.get_repo("test", "test-cache")

    # re-mock the repos request to a 404, should raise an exception if called directly
    httpretty.register_uri(
        httpretty.GET,
        "https://api.github.com/repos/test/test-cache",
        status=404,
        body=json.dumps({"message": "Not found"}),
    )

    if use_cache:
        # The client uses the cached successful response.
        client.get_repo("test", "test-cache")
    else:
        # The client makes another request and receives the 404.
        with pytest.raises(GithubException, match="Not found"):
            client.get_repo("test", "test-cache")


def test_clear_cache(httpretty):
    # Mock the requests.
    httpretty.register_uri(
        httpretty.GET,
        "https://api.github.com/repos/test/foo",
        status=200,
        body=json.dumps({"name": "foo", "description": ""}),
    )
    httpretty.register_uri(httpretty.GET, "https://www.test.com/", status=200)

    # make sure we start with a fresh cache
    remove_cache_file_if_exists()
    client = GithubClient(use_cache=True)
    assert client.session.cache.urls() == []

    repo = client.get_repo("test", "foo")
    assert len(client.session.cache.urls()) == 1

    client.session.get("https://www.test.com/")
    assert len(client.session.cache.urls()) == 2

    # Clearing the repository cache leaves the unrelated URL.
    repo.clear_cache()
    assert client.session.cache.urls() == ["https://www.test.com/"]
