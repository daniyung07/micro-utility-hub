"""Thin HTTP routes for the YouTube and universal media downloader."""

import os

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    send_file,
    send_from_directory,
    url_for,
)
from flask_login import current_user, login_required

from app.forms import YouTubeDownloaderForm
from .service import (
    fetch_media_options,
    format_friendly_error,
    get_cookie_file,
    get_task_for_user,
    is_youtube_url,
    list_user_files,
    request_task_cancel,
    safe_user_file_path,
    start_download_task,
    user_download_dir,
)

downloader = Blueprint('downloader', __name__)


@downloader.route('/', methods=['GET', 'POST'])
@downloader.route('/download', methods=['GET', 'POST'])
@login_required
def download():
    """Fetch video/audio metadata for a submitted URL and show download options."""
    form = YouTubeDownloaderForm()
    media_info = None

    if form.validate_on_submit():
        url = form.youtube_url.data.strip()
        try:
            media_info = fetch_media_options(url, current_user.id, current_app)
            flash(f'Ready! Choose your download quality for "{media_info["title"]}".', 'info')
        except Exception as exc:
            has_cookies = bool(get_cookie_file(current_app)) if is_youtube_url(url) else False
            err_msg = format_friendly_error(str(exc), is_youtube=is_youtube_url(url), has_cookies=has_cookies)
            flash(f'Notice: {err_msg}', 'error')
            current_app.logger.error('Downloader processing error: %s', exc)

    return render_template(
        'downloader.html',
        title='Media Downloader',
        form=form,
        media_info=media_info,
        active_page='downloader',
    )


@downloader.route('/initiate/<string:task_key>', methods=['POST'])
@login_required
def initiate_download(task_key):
    """Start a background download for a server-cached stream option."""
    payload, status_code = start_download_task(current_app, task_key, current_user.id)
    return jsonify(payload), status_code


@downloader.route('/status/<string:task_key>', methods=['GET'])
@login_required
def download_status(task_key):
    """Return JSON progress details for a user's download task."""
    task = get_task_for_user(task_key, current_user.id)
    if not task:
        return jsonify({'status': 'not_found', 'message': 'Task not found or expired.'}), 404

    response_data = {
        'status': task.get('status', 'starting'),
        'progress': task.get('progress', 0),
        'speed_str': task.get('speed_str', ''),
        'eta_str': task.get('eta_str', ''),
        'download_name': task.get('download_name', ''),
    }
    if task.get('status') == 'complete':
        response_data['download_url'] = url_for('downloader.get_final_file', task_key=task_key)
    elif task.get('status') == 'error':
        response_data['message'] = task.get('error_message', 'An unknown error occurred.')

    return jsonify(response_data)


@downloader.route('/get_final/<string:task_key>', methods=['GET'])
@login_required
def get_final_file(task_key):
    """Serve a completed downloaded file belonging to the current user."""
    task = get_task_for_user(task_key, current_user.id)
    if not task or task.get('status') != 'complete' or not task.get('filepath'):
        flash('Download not found, not complete, or unauthorized.', 'error')
        return redirect(url_for('downloader.download'))

    file_path = task['filepath']
    if not os.path.isfile(file_path):
        flash('Error: Downloaded file is missing on the server.', 'error')
        return redirect(url_for('downloader.download'))

    download_name = task.get('download_name') or os.path.basename(file_path)
    return send_file(file_path, as_attachment=True, download_name=download_name)


@downloader.route('/cancel/<string:task_key>', methods=['POST'])
@login_required
def cancel_download(task_key):
    """Request cancellation for an active download task."""
    payload, status_code = request_task_cancel(task_key, current_user.id)
    return jsonify(payload), status_code


@downloader.route('/my-files', methods=['GET'])
@login_required
def my_files():
    """Display saved media files belonging to the current user."""
    try:
        files_list = list_user_files(current_app, current_user.id)
    except Exception as exc:
        flash(f'Error reading downloads directory: {exc}', 'error')
        current_app.logger.error('Error listing files for user %s: %s', current_user.id, exc)
        files_list = []

    return render_template(
        'downloader_files.html',
        files=files_list,
        active_page='my_files',
        title='My Downloads',
    )


@downloader.route('/get-file/<path:filename>', methods=['GET'])
@login_required
def get_file(filename):
    """Serve a saved file from the current user's download directory."""
    safe_path = safe_user_file_path(current_app, current_user.id, filename)
    if not safe_path:
        abort(400, 'Invalid filename.')

    directory = user_download_dir(current_app, current_user.id)
    try:
        return send_from_directory(directory, filename, as_attachment=True)
    except FileNotFoundError:
        abort(404)


@downloader.route('/delete-file/<path:filename>', methods=['POST'])
@login_required
def delete_file(filename):
    """Delete a saved file from the current user's download directory."""
    safe_path = safe_user_file_path(current_app, current_user.id, filename)
    if not safe_path:
        abort(400, 'Invalid filename.')

    try:
        if os.path.isfile(safe_path):
            os.remove(safe_path)
            flash(f'"{filename}" has been deleted successfully.', 'success')
        else:
            flash('File not found.', 'error')
    except OSError as exc:
        flash(f'Error deleting file: {exc}', 'error')
        current_app.logger.error('Error deleting file %s for user %s: %s', filename, current_user.id, exc)

    return redirect(url_for('downloader.my_files'))
