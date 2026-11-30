import argparse
import json
import os
import sys
from collections import defaultdict
from pathlib import Path
from urllib.parse import quote

import requests

SEARCH_URL = "https://api.postman.com/search"
RESET = "\033[0m"
COLORS = {
    "blue": "\033[34m",
    "cyan": "\033[36m",
    "gray": "\033[90m",
    "green": "\033[32m",
    "red": "\033[31m",
    "yellow": "\033[33m",
    "purple": "\033[35m",
}
METHOD_COLORS = {
    "DELETE": "red",
    "GET": "green",
    "PATCH": "purple",
    "POST": "purple",
    "PUT": "blue",
}

def colorize(text, color, enabled):
    if not enabled:
        return str(text)
    return f"{COLORS[color]}{text}{RESET}"


def search_requests(keyword, api_key=None):
    payload = {
        "elementType": "requests",
        "q": keyword,
        "ownership": "external",
        "filters": {
            "$and": [
                {"visibility": {"$eq": "public"}}
            ]
        }
    }

    headers = {}

    if api_key:
        headers["X-Api-Key"] = api_key

    results = []
    cursor = None

    while True:
        params = {"limit": 25}

        if cursor:
            params["cursor"] = cursor

        response = requests.post(
            SEARCH_URL,
            json=payload,
            params=params,
            headers=headers,
            timeout=30
        )

        response.raise_for_status()
        data = response.json()

        results.extend(data.get("data", []))

        cursor = data.get("meta", {}).get("nextCursor")

        if not cursor:
            break

    return results


def find_matching_fields(obj, keyword, path=""):
    matches = []

    if isinstance(obj, dict):
        for key, value in obj.items():
            current_path = f"{path}.{key}" if path else key

            matches.extend(
                find_matching_fields(
                    value,
                    keyword,
                    current_path
                )
            )

    elif isinstance(obj, list):
        for index, value in enumerate(obj):
            current_path = f"{path}[{index}]"

            matches.extend(
                find_matching_fields(
                    value,
                    keyword,
                    current_path
                )
            )

    elif isinstance(obj, str):
        try:
            decoded = json.loads(obj)
        except json.JSONDecodeError:
            decoded = None

        if isinstance(decoded, (dict, list)):
            matches.extend(find_matching_fields(decoded, keyword, path))
        elif keyword.lower() in obj.lower():
            matches.append({
                "field": path,
                "value": obj
            })

    return matches

def extract_urls(obj):
    urls = []

    def visit(value):
        if isinstance(value, dict):
            pair_name = value.get("key", value.get("name", ""))
            if str(pair_name).lower().endswith("url"):
                pair_value = value.get("value")
                if isinstance(pair_value, str):
                    urls.append(pair_value)

            for key, child in value.items():
                normalized_key = str(key).lower()
                if (
                    normalized_key in {"url", "uri", "endpoint"}
                    or normalized_key.endswith("url")
                ):
                    if isinstance(child, str):
                        urls.append(child)
                    elif isinstance(child, dict):
                        for nested_key in ("raw", "href"):
                            nested_url = child.get(nested_key)
                            if isinstance(nested_url, str):
                                urls.append(nested_url)
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)
        elif isinstance(value, str):
            try:
                decoded = json.loads(value)
            except json.JSONDecodeError:
                return

            if isinstance(decoded, (dict, list)):
                visit(decoded)

    visit(obj)
    return list(dict.fromkeys(urls))

def group_matches_by_value(matches):
    grouped = {}
    for match in matches:
        value = str(match["value"])
        fields = grouped.setdefault(value, [])
        if match["field"] not in fields:
            fields.append(match["field"])
    return grouped

def group_by_collection(results, keyword):
    collections = defaultdict(list)

    for item in results:

        matches = find_matching_fields(item, keyword)

        if not matches:
            continue

        urls = extract_urls(item)
        collection = item.get("collection") or {}

        if isinstance(collection, dict):
            collection_name = collection.get("name", "Unknown")
            collection_id = collection.get("id")
        else:
            collection_name = "Unknown"
            collection_id = collection if isinstance(collection, str) else None

        group_id = collection_id or collection_name

        collections[group_id].append({
            "name": item.get("name", "Unknown"),
            "method": item.get("method", "Unknown"),
            "matches": matches,
            "urls": urls,
            "collection_name": collection_name,
            "collection_id": collection_id,
        })

    return collections

def format_results(collections, keyword, use_color=None):
    if use_color is None:
        use_color = (
            sys.stdout.isatty()
            and "NO_COLOR" not in os.environ
            and os.environ.get("TERM") != "dumb"
        )

    total_requests = sum(len(items) for items in collections.values())
    lines = [
        f'\nKeyword: {keyword}',
        f"{len(collections)} collections, {total_requests} matching requests"
    ]

    if not collections:
        lines.append("\nNo matching requests found.")
        return "\n".join(lines)

    for collection_index, requests_list in enumerate(collections.values()):
        collection_name = requests_list[0]["collection_name"]
        collection_title = colorize(
            f"{collection_name} ({len(requests_list)} "
            f"{'request' if len(requests_list) == 1 else 'requests'})",
            "cyan",
            use_color
        )
        if collection_index:
            lines.extend(["", colorize("|--------------------------------------------------------------------------------------------|", "gray", use_color), ""])
        else:
            lines.append("")
        lines.append(collection_title)
        collection_id = requests_list[0].get("collection_id")
        if collection_id:
            collection_api_url = (
                "https://www.postman.com/_api/collection/"
                f"{quote(str(collection_id), safe='')}?populate=true"
            )
            lines.append(
                f"{colorize('Found Collection API: ', 'gray', use_color)}"
                f"{colorize(collection_api_url, 'cyan', use_color)}"
            )
            lines.append("")

        for request_index, request in enumerate(requests_list):
            if request_index:
                lines.append("")

            method = str(request["method"]).strip()
            method_color = METHOD_COLORS.get(str(method).upper(), "magenta")
            label = colorize(f"[{method}]", method_color, use_color)

            grouped_matches = group_matches_by_value(request["matches"])
            matched_values = set(grouped_matches)
            request_name = request["name"]
            display_name = str(request_name).strip()
            if str(request_name) in matched_values:
                lines.append(f"  {label}")
            else:
                lines.append(f"  {label} {display_name}")

            additional_urls = [
                url for url in request["urls"]
                if url not in matched_values
            ]
            if additional_urls:
                for url in additional_urls:
                    lines.append(f"    URL: {url}")
            elif not request["urls"]:
                lines.append("    URL: Unavailable in search result")

            for value, fields in grouped_matches.items():
                field_list = ", ".join(fields)
                field_list = colorize(field_list, "yellow", use_color)
                lines.append(f"    {field_list} = {value}")

    return "\n".join(lines)

def display_results(collections, keyword, use_color=None):
    print(format_results(collections, keyword, use_color))


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Search fields in public Postman requests/collections"
    )

    parser.add_argument(
        "-k",
        "--keywords",
        nargs="+",
        required=True,
        help="One or more search keywords (space seperated) example: keyword1 keyword2"
    )

    parser.add_argument(
        "--api-key",
        help="Optional Postman API key, may provide more search results"
    )

    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        help="Output plain-text results to file"
    )

    args = parser.parse_args(argv)
    file_results = []

    for keyword in args.keywords:
        try:
            results = search_requests(
                keyword,
                args.api_key
            )

            collections = group_by_collection(
                results,
                keyword
            )

            display_results(collections, keyword)
            file_results.append(
                format_results(collections, keyword, use_color=False)
            )

        except requests.RequestException as error:
            print(
                f"Search failed for '{keyword}': {error}",
                file=sys.stderr
            )
    if args.output:
        try:
            args.output.write_text(
                "\n\n".join(file_results) + ("\n" if file_results else ""),
                encoding="utf-8"
            )
        except OSError as error:
            print(
                f"Could not write results to '{args.output}': {error}",
                file=sys.stderr
            )
            return 1

        print(f"Results written to {args.output}", file=sys.stderr)

    return 0

if __name__ == "__main__":
    raise SystemExit(main())
