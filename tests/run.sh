#!/bin/bash
# Headless tests (RPP round-trip, annotations, peaks, mixer, render, silent playback).
cd "$(dirname "$(readlink -f "$0")")/.."
exec python3 -m unittest tests.test_rpp tests.test_annotations tests.test_audio "$@"
