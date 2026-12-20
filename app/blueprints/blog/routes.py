"""Blog and notes CRUD routes."""

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_

from app import db
from app.forms import PostForm
from app.models import Post

blog = Blueprint('blog', __name__)


@blog.route('/')
def blog_index():
    """Display all blog posts with optional case-insensitive search filtering."""
    search_query = (request.args.get('search') or '').strip()
    query = Post.query

    if search_query:
        pattern = f'%{search_query}%'
        query = query.filter(or_(Post.title.ilike(pattern), Post.content.ilike(pattern)))

    posts = query.order_by(Post.date_posted.desc()).all()
    return render_template('blog_index.html', title='Blog Index', posts=posts, active_page='blog')


@blog.route('/post/new', methods=['GET', 'POST'])
@login_required
def new_post():
    """Create a new blog post for the authenticated user."""
    form = PostForm()
    if form.validate_on_submit():
        post = Post(
            title=form.title.data.strip(),
            content=form.content.data.strip(),
            post_author=current_user,
        )
        db.session.add(post)
        db.session.commit()

        flash('Your post has been created!', 'success')
        return redirect(url_for('blog.view_post', post_id=post.id))

    return render_template('create_post.html', title='New Post', form=form, active_page='blog')


@blog.route('/post/<int:post_id>/view', methods=['GET'])
def view_post(post_id):
    """Display a single blog post."""
    post = db.get_or_404(Post, post_id)
    return render_template('view_post.html', title=post.title, post=post, active_page='blog')


@blog.route('/post/<int:post_id>/edit', methods=['GET', 'POST'])
@login_required
def edit_post(post_id):
    """Edit an existing blog post, restricted to its author."""
    post = db.get_or_404(Post, post_id)
    if post.user_id != current_user.id:
        flash('You are not authorized to edit this post.', 'error')
        return redirect(url_for('blog.view_post', post_id=post.id))

    form = PostForm(obj=post)
    if form.validate_on_submit():
        post.title = form.title.data.strip()
        post.content = form.content.data.strip()
        db.session.commit()
        flash('Your post has been updated!', 'success')
        return redirect(url_for('blog.view_post', post_id=post.id))

    return render_template('edit_post.html', title='Edit Post', form=form, post=post, active_page='blog')


@blog.route('/post/<int:post_id>/delete', methods=['POST'])
@login_required
def delete_post(post_id):
    """Delete a blog post, restricted to its author."""
    post = db.get_or_404(Post, post_id)
    if post.user_id != current_user.id:
        flash('You are not authorized to delete this post.', 'error')
        return redirect(url_for('blog.view_post', post_id=post.id))

    db.session.delete(post)
    db.session.commit()

    flash('Your post has been deleted!', 'success')
    return redirect(url_for('blog.blog_index'))