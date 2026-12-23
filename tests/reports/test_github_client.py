import json
from base64 import b64encode
from datetime import UTC, datetime

import pytest
from furl import furl
from requests.exceptions import HTTPError

from reports.github_client import (
    GithubClient,
    GithubContentFile,
    GithubException,
    GithubRepo,
)

from ..conftest import remove_cache_file_if_exists


def register_uri(httpretty, path, queryparams=None, status=200, body=None):
    url = furl("https://api.github.com")
    url.path.segments += [*path.split("/")]
    if queryparams:
        url.add(queryparams)
    httpretty.register_uri(
        httpretty.GET,
        url.url,
        status=status,
        body=json.dumps(body if body is not None else ""),
        match_querystring=True,
    )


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
    register_uri(
        httpretty,
        "repos/opensafely/missing",
        status=404,
        body={"message": "Not Found"},
    )

    client = GithubClient(use_cache=False)
    response = client.get(
        ["repos", "opensafely", "missing"],
        client.headers,
    )

    assert response.status_code == 404
    assert response.json()["message"] == "Not Found"


def test_get_json_returns_decoded_response(httpretty):
    register_uri(
        httpretty,
        "repos/opensafely/test",
        body={"name": "test"},
    )

    client = GithubClient(use_cache=False)

    assert client.get_json(["repos", "opensafely", "test"]) == {"name": "test"}


def test_get_json_raises_for_rate_limit(httpretty):
    register_uri(
        httpretty,
        "repos/opensafely/test",
        status=403,
        body={"message": "API rate limit exceeded"},
    )

    client = GithubClient(use_cache=False)

    with pytest.raises(GithubException, match="API rate limit exceeded"):
        client.get_json(["repos", "opensafely", "test"])


def test_get_json_raises_for_unexpected_http_error(httpretty):
    register_uri(
        httpretty,
        "repos/opensafely/test",
        status=500,
        body={"message": "Server error"},
    )

    client = GithubClient(use_cache=False)

    with pytest.raises(HTTPError):
        client.get_json(["repos", "opensafely", "test"])


def test_get_repo(httpretty):
    register_uri(
        httpretty,
        "repos/opensafely/test",
        body={"description": "A test repository"},
    )

    client = GithubClient(use_cache=False)
    repo = client.get_repo("opensafely", "test")

    assert repo.owner == "opensafely"
    assert repo.name == "test"
    assert repo.about == "A test repository"


def test_get_repo_not_found(httpretty):
    register_uri(
        httpretty,
        "repos/opensafely/missing",
        status=404,
        body={"message": "Not Found"},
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
    register_uri(
        httpretty,
        "repos/test/test-cache",
        body={"name": "foo", "description": ""},
    )
    client.get_repo("test", "test-cache")

    # re-mock the repos request to a 404, should raise an exception if called directly
    register_uri(
        httpretty,
        "repos/test/test-cache",
        status=404,
        body={"message": "Not found"},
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
    register_uri(
        httpretty,
        "repos/test/foo",
        body={"name": "foo", "description": ""},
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


def test_github_repo_get_contents_single_file(httpretty):
    repo = GithubRepo(client=GithubClient(use_cache=False), owner="test", name="foo")
    str_content = """
        <html>
            <head>
                <style type="text/css">body {margin: 0;}</style>
                <style type="text/css">a {background-color: red;}</style>
                <script src="https://a-js-package.js"></script>
            </head>
            <body><p>foo</p></body>
        </html>
    """
    # Content retrieved from GitHub is base64-encoded, decoded to str for json
    b64_content = b64encode(bytes(str_content, encoding="utf-8")).decode()
    # Mock the github request
    reponse_json = {
        "name": "test-file.html",
        "path": "test-folder/test-file.html",
        "sha": "abcd1234",
        "size": 1234,
        "encoding": "base64",
        "content": b64_content,
    }
    register_uri(
        httpretty,
        "repos/test/foo/contents/test-folder/test-file.html",
        queryparams={"ref": "main"},
        body=reponse_json,
    )

    commits_response = [{"commit": {"committer": {"date": "2021-03-01T10:00:00Z"}}}]
    register_uri(
        httpretty,
        "repos/test/foo/commits",
        queryparams={
            "sha": "main",
            "path": "test-folder/test-file.html",
            "per_page": 1,
        },
        body=commits_response,
    )

    content_file = repo.get_contents("test-folder/test-file.html", ref="main")
    assert content_file.name == "test-file.html"
    # decoded content retrieves the original str contents
    assert content_file.decoded_content == str_content

    # get contents with content fetch type
    content_file, fetch_type = repo.get_contents(
        "test-folder/test-file.html", ref="main", return_fetch_type=True
    )
    assert content_file.name == "test-file.html"
    assert fetch_type == "contents"


def test_github_repo_get_last_updated(httpretty):
    repo = GithubRepo(client=GithubClient(use_cache=False), owner="test", name="foo")
    commit_dates = [
        "2021-03-01T10:00:00Z",
        "2021-02-14T10:00:00Z",
        "2021-02-01T10:00:00Z",
    ]
    commits_response = [
        {"commit": {"committer": {"date": commit_date}}} for commit_date in commit_dates
    ]
    register_uri(
        httpretty,
        "repos/test/foo/commits",
        queryparams={
            "sha": "main",
            "path": "test-folder/test-file.html",
            "per_page": 1,
        },
        body=commits_response,
    )

    last_updated = repo.get_last_updated(path="test-folder/test-file.html", ref="main")
    assert last_updated == datetime(2021, 3, 1, 10, 0, 0, tzinfo=UTC)


def test_get_last_updated_without_commits(httpretty):
    repo = GithubRepo(
        client=GithubClient(use_cache=False),
        owner="test",
        name="foo",
    )

    register_uri(
        httpretty,
        "repos/test/foo/commits",
        queryparams={
            "sha": "main",
            "path": "test-folder/test-file.html",
            "per_page": 1,
        },
        body=[],
    )

    with pytest.raises(
        GithubException,
        match="No commits found for 'test-folder/test-file.html' at ref 'main'",
    ):
        repo.get_last_updated("test-folder/test-file.html", "main")


@pytest.mark.parametrize(
    "status_code,body,expected_exception,expected_match",
    [
        (404, {"message": "Not found"}, GithubException, "Not found"),
        (
            403,
            {"errors": [{"code": "other_code", "message": "An unexpected 403"}]},
            HTTPError,
            "Forbidden for url",
        ),
        (
            401,
            {"errors": [{"code": "other_code", "message": "An unexpected 401"}]},
            HTTPError,
            "Unauthorized for url",
        ),
        (
            403,
            {
                "unknown": [
                    {"code": "other_code", "message": "A 403 without an 'errors' key"}
                ]
            },
            GithubException,
            "A 403 without an 'errors' key",
        ),
    ],
)
def test_github_repo_get_contents_exceptions(
    httpretty, status_code, body, expected_exception, expected_match
):
    """
    Test expected and unexpected exceptions from get_contents
    """
    repo = GithubRepo(client=GithubClient(use_cache=False), owner="test", name="foo")
    # Mock the github request
    register_uri(
        httpretty,
        "repos/test/foo/contents/test-folder/test-file.html",
        queryparams={"ref": "main"},
        status=status_code,
        body=body,
    )
    with pytest.raises(expected_exception, match=expected_match):
        repo.get_contents("test-folder/test-file.html", ref="main")


@pytest.mark.parametrize(
    "filepath,expected_filename",
    [
        ("test-folder/test-file.html", "test-file.html"),
        ("test-folder/test-file1.html", "test-file1.html"),
        ("test-folder/test-file2.html", None),
    ],
)
def test_github_repo_matching_file_from_parent_contents(
    httpretty, filepath, expected_filename
):
    repo = GithubRepo(client=GithubClient(use_cache=False), owner="test", name="foo")
    # Mock the github requests
    # get the parent folder contents
    response_json = [
        {
            "name": "test-file.html",
            "path": "test-folder/test-file.html",
            "sha": "abcd1234",
            "size": 1234,
            "encoding": "base64",
        },
        {
            "name": "test-file1.html",
            "path": "test-folder/test-file1.html",
            "sha": "abcd2345",
            "size": 1234,
            "encoding": "base64",
        },
    ]
    register_uri(
        httpretty,
        "repos/test/foo/contents/test-folder",
        queryparams={"ref": "main"},
        body=response_json,
    )

    matching_file = repo.get_matching_file_from_parent_contents(filepath, "main")
    if expected_filename is None:
        assert matching_file is None
    else:
        assert matching_file.name == expected_filename


def test_github_repo_get_contents_folder(httpretty):
    repo = GithubRepo(client=GithubClient(use_cache=False), owner="test", name="foo")
    # Mock the github request
    response_json = [
        {
            "name": "test-file1.html",
            "path": "test-folder/test-file1.html",
            "sha": "abcd1234",
            "size": 1234,
            "encoding": "base64",
        },
        {
            "name": "test-file2.html",
            "path": "test-folder/test-file2.html",
            "sha": "abcd5678",
            "size": 1234,
            "encoding": "base64",
        },
    ]
    register_uri(
        httpretty,
        "repos/test/foo/contents/test-folder",
        queryparams={"ref": "main"},
        body=response_json,
    )
    contents = repo.get_contents("test-folder", ref="main")
    assert isinstance(contents, list)
    assert len(contents) == 2
    assert contents[0].name == "test-file1.html"
    assert contents[1].name == "test-file2.html"
    # decoded content returns None when the ContntFile was generated from a list of files
    # returned from github
    assert contents[0].decoded_content is None
    assert contents[1].decoded_content is None


def test_github_repo_get_contents_from_git_blob(httpretty):
    repo = GithubRepo(client=GithubClient(use_cache=False), owner="test", name="foo")
    str_content = """
        <html>
            <head>
                <style type="text/css">body {margin: 0;}</style>
                <style type="text/css">a {background-color: red;}</style>
                <script src="https://a-js-package.js"></script>
            </head>
            <body><p>foo</p></body>
        </html>
    """
    # Content retrieved from GitHub is base64-encoded, decoded to str for json
    b64_content = b64encode(bytes(str_content, encoding="utf-8")).decode()
    # Mock the github requests
    # get the parent folder contents
    response_json = [
        {
            "name": "test-file.html",
            "path": "test-folder/test-file.html",
            "sha": "abcd1234",
            "size": 1234,
            "encoding": "base64",
        },
    ]
    register_uri(
        httpretty,
        "repos/test/foo/contents/test-folder",
        queryparams={"ref": "main"},
        body=response_json,
    )

    # get the git blob
    response_json = {
        "sha": "abcd1234",
        "size": 1234,
        "encoding": "base64",
        "content": b64_content,
    }
    register_uri(httpretty, "repos/test/foo/git/blobs/abcd1234", body=response_json)

    # get the commits for last updated
    commits_response = [{"commit": {"committer": {"date": "2021-03-01T10:00:00Z"}}}]
    register_uri(
        httpretty,
        "repos/test/foo/commits",
        queryparams={
            "sha": "main",
            "path": "test-folder/test-file.html",
            "per_page": 1,
        },
        body=commits_response,
    )

    content_file = repo.get_contents(
        "test-folder/test-file.html", "main", from_git_blob=True
    )
    # decoded content retrieves the original str contents
    assert content_file.decoded_content == str_content


def test_github_repo_get_contents_too_large_file(httpretty):
    """
    Test get_contents with a too-large file resorts to fetching content from the git blob
    """
    repo = GithubRepo(client=GithubClient(use_cache=False), owner="test", name="foo")
    str_content = """
        <html>
            <head>
                <style type="text/css">body {margin: 0;}</style>
                <style type="text/css">a {background-color: red;}</style>
                <script src="https://a-js-package.js"></script>
            </head>
            <body><p>foo</p></body>
        </html>
    """
    # Content retrieved from GitHub is base64-encoded, decoded to str for json
    b64_content = b64encode(bytes(str_content, encoding="utf-8")).decode()

    # Mock the github requests
    # First tries the contents endpoint and gets a 200 with an empty content field.
    register_uri(
        httpretty,
        "repos/test/foo/contents/test-folder/test-file.html",
        status=200,
        queryparams={"ref": "main"},
        body={
            "name": "test-file.html",
            "path": "test-folder/test-file.html",
            "sha": "abcd1234",
            "size": 1234,
            "encoding": "base64",
            "content": "",
        },
    )

    # gets the parent folder contents
    register_uri(
        httpretty,
        "repos/test/foo/contents/test-folder",
        status=200,
        queryparams={"ref": "main"},
        body=[
            {
                "name": "test-file.html",
                "path": "test-folder/test-file.html",
                "sha": "abcd1234",
                "size": 1234,
                "encoding": "base64",
            },
        ],
    )

    # then gets the git blob
    register_uri(
        httpretty,
        "repos/test/foo/git/blobs/abcd1234",
        status=200,
        body={
            "sha": "abcd1234",
            "size": 1234,
            "encoding": "base64",
            "content": b64_content,
        },
    )

    # get the commits for last updated
    commits_response = [{"commit": {"committer": {"date": "2021-03-01T10:00:00Z"}}}]
    register_uri(
        httpretty,
        "repos/test/foo/commits",
        queryparams={
            "sha": "main",
            "path": "test-folder/test-file.html",
            "per_page": 1,
        },
        body=commits_response,
    )

    content_file = repo.get_contents("test-folder/test-file.html", ref="main")
    assert content_file.decoded_content == str_content
    assert content_file.last_updated == datetime(2021, 3, 1, 10, 0, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    "path, parent_path",
    [
        ("test-folder/report.html", "test-folder"),
        ("report.html", ""),
    ],
)
def test_github_repo_get_parent_contents(httpretty, path, parent_path):
    repo = GithubRepo(
        client=GithubClient(use_cache=False),
        owner="test",
        name="foo",
    )

    register_uri(
        httpretty,
        f"repos/test/foo/contents/{parent_path}",
        queryparams={"ref": "main"},
        body=[
            {"name": "report.html", "sha": "abcd1234"},
            {"name": "another.html", "sha": "abcd5678"},
        ],
    )

    contents = repo.get_parent_contents(path, ref="main")

    assert contents[0].name == "report.html"
    assert contents[1].name == "another.html"


def test_get_contents_from_git_blob(httpretty):
    repo = GithubRepo(
        client=GithubClient(use_cache=False),
        owner="test",
        name="foo",
    )

    # The parent folder contains the file and its blob SHA.
    register_uri(
        httpretty,
        "repos/test/foo/contents/test-folder",
        queryparams={"ref": "main"},
        body=[
            {"name": "report.html", "sha": "abcd1234"},
        ],
    )

    # GitHub returns the blob for that SHA.
    blob_response = {
        "sha": "abcd1234",
        "encoding": "base64",
        "content": "SGVsbG8=",
    }
    register_uri(
        httpretty,
        "repos/test/foo/git/blobs/abcd1234",
        body=blob_response,
    )

    result = repo.get_contents_from_git_blob(
        "test-folder/report.html",
        "main",
    )

    assert result == blob_response


def test_get_contents_from_git_blob_when_file_is_missing(httpretty):
    repo = GithubRepo(
        client=GithubClient(use_cache=False),
        owner="test",
        name="foo",
    )

    register_uri(
        httpretty,
        "repos/test/foo/contents/test-folder",
        queryparams={"ref": "main"},
        body=[{"name": "another.html", "sha": "abcd1234"}],
    )

    with pytest.raises(
        GithubException,
        match="File 'test-folder/report.html' not found at ref 'main'",
    ):
        repo.get_contents_from_git_blob("test-folder/report.html", "main")

    # Only the parent-folder request should be made.
    assert len(httpretty.latest_requests()) == 1


def test_get_git_blob(httpretty):
    repo = GithubRepo(
        client=GithubClient(use_cache=False),
        owner="test",
        name="foo",
    )
    blob_response = {
        "sha": "abcd1234",
        "encoding": "base64",
        "content": "SGVsbG8=",
    }
    register_uri(
        httpretty,
        "repos/test/foo/git/blobs/abcd1234",
        body=blob_response,
    )

    blob = repo.get_git_blob("abcd1234")

    assert blob == blob_response


def test_get_commits_for_file(httpretty):
    repo = GithubRepo(
        client=GithubClient(use_cache=False),
        owner="test",
        name="foo",
    )

    commits_response = [
        {"commit": {"committer": {"date": "2021-03-01T10:00:00Z"}}},
        {"commit": {"committer": {"date": "2021-02-14T10:00:00Z"}}},
    ]
    register_uri(
        httpretty,
        "repos/test/foo/commits",
        queryparams={
            "sha": "main",
            "path": "test-folder/report.html",
            "per_page": 2,
        },
        body=commits_response,
    )

    commits = repo.get_commits_for_file(
        path="test-folder/report.html",
        ref="main",
        number_of_commits=2,
    )

    assert commits == commits_response


def test_github_content_file_from_json():
    last_updated = datetime(2021, 3, 1, 10, 0, 0, tzinfo=UTC)
    response = {
        "name": "report.html",
        "content": "SGVsbG8=",
        "last_updated": last_updated,
        "sha": "abcd1234",
    }

    file = GithubContentFile.from_json(response)

    assert file.name == "report.html"
    assert file.content == "SGVsbG8="
    assert file.last_updated == last_updated
    assert file.sha == "abcd1234"


@pytest.mark.parametrize(
    "content, expected",
    [
        ("SGVsbG8=", "Hello"),
        (None, None),
        ("", None),
    ],
)
def test_github_content_file_decoded_content(content, expected):
    file = GithubContentFile(
        name="report.html",
        last_updated=None,
        content=content,
        sha="abcd1234",
    )

    assert file.decoded_content == expected
