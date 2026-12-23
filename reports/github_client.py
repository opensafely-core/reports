import json
from base64 import b64decode
from datetime import datetime
from os import environ
from pathlib import Path

import requests
import requests_cache
from furl import furl


class GithubException(Exception):
    """An error accessing a report's GitHub source."""


class GithubClient:
    """A connection to the Github API, optionally uses request caching"""

    # Set from GITHUB_USER_AGENT environment variable; a string to identify the application
    user_agent = environ.get("GITHUB_USER_AGENT", "")
    # The base github api url
    base_url = "https://api.github.com"

    def __init__(
        self, use_cache=False, token=None, expire_after=-1, urls_expire_after=None
    ):
        """
        Args:
            use_cache (bool): whether to use request caching; defaults to False
            token (str): GitHub token. Optional; required to access private repos and avoid anonymous rate-limiting
            expire_after (int): For cached requests, set a global expiry for the session (default = -1; never expires)
            urls_expire_after (dict): Set expiry on specific url patterns (falls back to `expire_after` if no match found), e.g.
            urls_expire_after = {
                '*/branches': 60 * 5, # expire requests to get branches after 5 mins
                '*/commits': 30,  # expire requests to get commits after 30 secs
            }
        """

        token = token or environ.get("GITHUB_TOKEN", None)

        # Sets headers with token if provided and initialises session
        self.headers = {
            "Accept": "application/vnd.github.v3+json",
            "User-Agent": self.user_agent,
        }
        if token:
            self.headers["Authorization"] = f"token {token}"

        if use_cache:
            self.session = requests_cache.CachedSession(
                backend="sqlite",
                cache_name=environ.get("REQUESTS_CACHE_NAME", "http_cache"),
                expire_after=expire_after,
                urls_expire_after=urls_expire_after,
            )
        else:
            self.session = requests.Session()

    def get(self, path_segments, headers, **params):
        """
        Send a GET request to the GitHub API.

        Args:
            path_segments (list of str): segments of path after the base url
            headers: headers to pass to the request
            **params: any querystring args to be added (k=v pairs)

        Returns: HTTP Response
        """
        url = furl(self.base_url)
        url.path.segments += path_segments
        if params:
            url.add(params)

        return self.session.get(url.url, headers=headers)

    def get_json(self, path_segments, **params):
        """
        Fetch JSON data from the GitHub API.

        Args:
            path_segments (list of str): segments of path after the base url
            **params: optional querystring args to be added (k=v pairs)

        Returns:
            The decoded JSON response

        Raises:
            GithubException: For a 404 or a 403 response.
            HTTPError: For other unsuccessful HTTP responses.
        """
        response = self.get(path_segments, self.headers, **params)

        # Report some expected errors
        if response.status_code == 403 and "errors" not in response.json():
            raise GithubException(json.dumps(response.json()))

        if response.status_code == 404:
            raise GithubException(response.json()["message"])

        # raise any other unexpected status
        response.raise_for_status()
        return response.json()

    def get_repo(self, owner, name):
        """
        Look up a repository on GitHub.

        Args:
            owner (str): The repository owner
            name (str): The repository name

        Returns:
            A GithubRepo for the requested repository.
        """
        response = self.get_json(["repos", owner, name])
        return GithubRepo(self, owner, name, about=response["description"])


class GithubRepo:
    """
    Interacts with a Github Repo

    Attributes:
        client (a GithubClient)
        owner (str): Repo owner
        name (str): Repo name
        about (str): Repo description
        repo_path_segments (list): base path segments for this repo, generated from owner and name
    """

    def __init__(self, client, owner, name, about=None):
        self.client = client
        self.owner = owner
        self.name = name
        self.about = about
        self.repo_path_segments = ["repos", owner, name]

    def get_contents(self, path, ref, return_fetch_type=False, from_git_blob=False):
        """
        Fetches the contents of a path and ref (branch/commit/tag)

        Args:
            path (str): path to the file or folder in the repo
            ref (str): branch/tag/sha
            return_fetch_type (bool): If true, also return the fetch type, "contents" or "blob".
            Defaults to false.
            from_git_blob (bool): If true, fetch the contents via git blob without first requesting
            the file from the contents endpoint. Defaults to False.

        Returns:
            a single GithubContentFile if the path is a single file, or a list
            of GithubContentFiles if the path is a folder
            Optionally returns the fetch type

        """
        path_segments = [*self.repo_path_segments, "contents", *path.split("/")]

        if from_git_blob:
            contents = self.get_contents_from_git_blob(path, ref)
            fetch_type = "blob"

        else:
            fetch_type = "contents"
            contents = self.client.get_json(path_segments, ref=ref)

            # If this is a single file response and it's bigger than 1MB GitHub
            # returns an empty content key.  So get it via its blob instead.
            if isinstance(contents, dict) and not contents["content"]:
                contents = self.get_contents_from_git_blob(path, ref)
                fetch_type = "blob"

        if isinstance(contents, list):
            contents = [
                GithubContentFile.from_json({**content}) for content in contents
            ]
        else:
            contents["last_updated"] = self.get_last_updated(path, ref)
            contents = GithubContentFile.from_json(contents)

        if return_fetch_type:
            return contents, fetch_type
        return contents

    def get_parent_contents(self, path, ref):
        """
        Fetch the entries in the parent folder of a file or folder.

        Args:
            path (str): path to the file/folder in the repo
            ref (str): branch/tag/sha

        Returns:
            list of GithubContentFile
        """
        parent_folder_path = str(Path(path).parent)
        return self.get_contents(parent_folder_path, ref)

    def get_matching_file_from_parent_contents(self, path, ref):
        """
        Given a filepath, return the first matching file from the file's parent folder

        Args:
            path (str): path to the file in the repo
            ref (str): branch/tag/sha

        Returns:
            GithubContentFile | None: The first matching file, or None if the parent
            folder contains no entry with that name.
        """
        file_name = Path(path).name
        return next(
            (
                content_file
                for content_file in self.get_parent_contents(path, ref)
                if content_file.name == file_name
            ),
            None,
        )

    def get_contents_from_git_blob(self, path, ref):
        """
        Gets all the content files from the parent folder (this doesn't download the actual
        content itself, but returns a list of GithubContentFile objects, from which we can
        obtain sha for the relevant file)

        Args:
            path (str): path to the file in the repo
            ref (str): branch/tag/sha

        Returns:
            dict: The Git blob response from GitHub.

        Raises:
            GithubException: If the file isn't found in its parent folder.
        """
        # Find the file in the parent folder whose name matches the file we want
        matching_content_file = self.get_matching_file_from_parent_contents(path, ref)
        if matching_content_file is None:
            raise GithubException(f"File '{path}' not found at ref '{ref}'")

        blob = self.get_git_blob(matching_content_file.sha)
        return blob

    def get_git_blob(self, sha):
        """
        Fetches a git blob by sha

        Args:
            sha (str): blob sha

        Returns:
            dict
        """
        path_segments = [*self.repo_path_segments, "git", "blobs", sha]
        return self.client.get_json(path_segments)

    def get_commits_for_file(self, path, ref, number_of_commits=1):
        """
        Fetches commits for a file (just the latest commit by default)

        Args:
            path (str): path to the file in the repo
            ref (str): branch/tag/sha
            number_of_commits: number of commits to return (default 1)

        Returns:
            list of dicts: one for each commit
        """
        path_segments = [*self.repo_path_segments, "commits"]
        response = self.client.get_json(
            path_segments, sha=ref, path=path, per_page=number_of_commits
        )
        return response

    def get_last_updated(self, path, ref):
        """
        Finds the datetime of the last commit for a file

        Args:
            path (str): path to the file in the repo
            ref (str): branch/tag/sha

        Returns:
            datetime: a datetime instance of the last commit's committed date
        """
        commits = self.get_commits_for_file(path, ref, number_of_commits=1)
        if not commits:
            raise GithubException(f"No commits found for '{path}' at ref '{ref}'")

        last_commit_date = commits[0]["commit"]["committer"]["date"]
        # GitHub returns UTC timestamps with a trailing Z; normalize it to an
        # explicit UTC offset so strptime can create an aware datetime with %z.
        return datetime.strptime(
            last_commit_date.replace("Z", "+00:00"), "%Y-%m-%dT%H:%M:%S%z"
        )

    def clear_cache(self):
        """Clears all request cache urls for this repo"""
        cached_urls = self.client.session.cache.urls()
        repo_path = f"{self.owner}/{self.name}".lower()
        self.client.session.cache.delete(
            urls=filter(lambda url: repo_path in url.lower(), cached_urls)
        )


class GithubContentFile:
    """
    Holds information about a single file in a repo

    Attributes:
        name (str): filename
        last_updated (date): Date of last commit
        content (str): File content
        sha (str): file sha
    """

    def __init__(self, name, last_updated, content, sha):
        self.name = name
        self.last_updated = last_updated
        self.content = content
        self.sha = sha

    @classmethod
    def from_json(cls, json_input):
        """
        Creates an instance of this class from a api response json

        Args:
            json_input (dict): dict representing a file retrieved by the Github API

        Returns:
            GithubContentFile
        """
        return cls(
            name=json_input.get("name"),
            content=json_input.get("content"),
            last_updated=json_input.get("last_updated"),
            sha=json_input["sha"],
        )

    @property
    def decoded_content(self):
        """
        Decode the file's base64 content as UTF-8

        Returns:
            str | None: The decoded content, or None when no content is present.
        """
        # self.content may be None when /contents has returned a list of files
        if self.content:
            return b64decode(self.content).decode("utf-8")
