"""Personal task manager CRUD routes."""

from flask import Blueprint, flash, redirect, render_template, url_for
from flask_login import current_user, login_required

from app import db
from app.forms import TaskForm
from app.models import Task

tasks = Blueprint('tasks', __name__)


@tasks.route('/')
@login_required
def index():
    """Display the user's tasks with incomplete items first, newest on top."""
    user_tasks = (
        Task.query.filter_by(user_id=current_user.id)
        .order_by(Task.completed, Task.date_posted.desc())
        .all()
    )
    return render_template(
        'task_index.html',
        title='My To-Do List',
        user_tasks=user_tasks,
        active_page='tasks',
    )


@tasks.route('/new', methods=['GET', 'POST'])
@login_required
def new_task():
    """Create a new task owned by the current user."""
    form = TaskForm()
    if form.validate_on_submit():
        task = Task(
            title=form.title.data.strip(),
            content=form.content.data.strip(),
            task_owner=current_user,
        )
        db.session.add(task)
        db.session.commit()
        flash('Task added successfully!', 'success')
        return redirect(url_for('tasks.index'))

    return render_template('create_task.html', title='Add New Task', form=form, active_page='tasks')


@tasks.route('/<int:task_id>/complete', methods=['POST'])
@login_required
def complete_task(task_id):
    """Toggle a task's completion status."""
    task = db.get_or_404(Task, task_id)
    if task.user_id != current_user.id:
        flash('Error: You are not authorized to modify this task.', 'error')
        return redirect(url_for('tasks.index'))

    task.completed = not task.completed
    db.session.commit()

    if task.completed:
        flash(f'Task "{task.title}" marked as complete!', 'success')
    else:
        flash(f'Task "{task.title}" marked as incomplete.', 'info')

    return redirect(url_for('tasks.index'))


@tasks.route('/<int:task_id>/delete', methods=['POST'])
@login_required
def delete_task(task_id):
    """Delete a user-owned task."""
    task = db.get_or_404(Task, task_id)
    if task.user_id != current_user.id:
        flash('Error: You are not authorized to delete this task.', 'error')
        return redirect(url_for('tasks.index'))

    db.session.delete(task)
    db.session.commit()
    flash(f'Task "{task.title}" has been deleted.', 'success')
    return redirect(url_for('tasks.index'))