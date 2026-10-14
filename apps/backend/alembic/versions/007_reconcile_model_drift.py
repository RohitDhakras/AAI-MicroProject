"""Reconcile ORM model drift vs migrations 001-002.

Mismatches found (models vs migrated schema):

1. job_analyses: job_description_id->job_id; old columns (role_summary, seniority_level,
   years_experience_required, domain, *_json x4) replaced by summary, total_requirements,
   total_skills, raw_analysis_json.

2. job_requirements: job_description_id->job_id; old columns (requirement_type, normalized_text,
   weight, order_index) replaced by importance, extracted_skill, min_experience_years,
   confidence, source_section.

3. job_skill_requirements: job_description_id->job_id, job_requirement_id->requirement_id,
   normalized_name->normalized_skill; old columns (skill_category, requirement_type,
   min_years_experience, weight) replaced by category, importance, min_years, confidence.

4. job_matches: fully redesigned — job_description_id->job_id, added user_id/profile_id/
   target_type/breakdown_scores/score_weights/error_detail/updated_at, resume_version_id
   becomes nullable; old individual score columns removed.

5. job_match_items: job_requirement_id (nullable)->requirement_id (NOT NULL); old columns
   (evidence_text, candidate_source, candidate_source_id) replaced by matched_entity_type,
   matched_entity_id, matched_entity_name, evidence_summary, evidence_source.

Strategy: drop and recreate the four redesigned tables (no live data to preserve on fresh DB).
Rename job_analyses.job_description_id in-place (has data from seed).

Revision ID: 007_reconcile_model_drift
Revises: 006_agent_models
"""

import sqlalchemy as sa
from alembic import op

revision = '007_reconcile_model_drift'
down_revision = '006_agent_models'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ------------------------------------------------------------------ #
    # Drop dependent tables first (FK order)                              #
    # ------------------------------------------------------------------ #
    # job_match_items -> job_matches -> job_requirements / job_skill_requirements
    op.drop_index('ix_job_match_items_job_match_id', table_name='job_match_items')
    op.drop_table('job_match_items')

    op.drop_index('ix_job_matches_job_description_id', table_name='job_matches')
    op.drop_index('ix_job_matches_resume_version_id', table_name='job_matches')
    op.drop_table('job_matches')

    op.drop_index('ix_job_skill_requirements_job_description_id',
                  table_name='job_skill_requirements')
    op.drop_index('ix_job_skill_requirements_normalized_name',
                  table_name='job_skill_requirements')
    op.drop_table('job_skill_requirements')

    op.drop_index('ix_job_requirements_job_description_id', table_name='job_requirements')
    op.drop_index('ix_job_requirements_category', table_name='job_requirements')
    op.drop_index('ix_job_requirements_requirement_type', table_name='job_requirements')
    op.drop_table('job_requirements')

    # ------------------------------------------------------------------ #
    # 1. job_analyses — rename column + swap content in-place             #
    # ------------------------------------------------------------------ #
    op.drop_index('ix_job_analyses_job_description_id', table_name='job_analyses')
    op.drop_column('job_analyses', 'role_summary')
    op.drop_column('job_analyses', 'seniority_level')
    op.drop_column('job_analyses', 'years_experience_required')
    op.drop_column('job_analyses', 'domain')
    op.drop_column('job_analyses', 'responsibilities_json')
    op.drop_column('job_analyses', 'qualifications_json')
    op.drop_column('job_analyses', 'benefits_json')
    op.drop_column('job_analyses', 'constraints_json')
    op.alter_column('job_analyses', 'job_description_id', new_column_name='job_id')
    op.add_column('job_analyses', sa.Column('summary', sa.Text(), nullable=True))
    op.add_column('job_analyses', sa.Column(
        'total_requirements', sa.Integer(), nullable=False, server_default='0'))
    op.add_column('job_analyses', sa.Column(
        'total_skills', sa.Integer(), nullable=False, server_default='0'))
    op.add_column('job_analyses', sa.Column('raw_analysis_json', sa.JSON(), nullable=True))
    op.create_index('ix_job_analyses_job_id', 'job_analyses', ['job_id'], unique=True)

    # ------------------------------------------------------------------ #
    # 2. job_requirements — recreate with new schema                      #
    # ------------------------------------------------------------------ #
    op.create_table(
        'job_requirements',
        sa.Column('id', sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column('job_id', sa.Uuid(as_uuid=True),
                  sa.ForeignKey('job_descriptions.id', ondelete='CASCADE'),
                  nullable=False),
        sa.Column('text', sa.Text(), nullable=False),
        sa.Column('category', sa.String(length=50), nullable=False, server_default='OTHER'),
        sa.Column('importance', sa.String(length=50), nullable=False, server_default='UNKNOWN'),
        sa.Column('extracted_skill', sa.String(length=255), nullable=True),
        sa.Column('min_experience_years', sa.Float(), nullable=True),
        sa.Column('confidence', sa.Float(), nullable=False, server_default='1.0'),
        sa.Column('source_section', sa.String(length=100), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_job_requirements_job_id', 'job_requirements', ['job_id'])
    op.create_index('ix_job_requirements_job_cat', 'job_requirements', ['job_id', 'category'])
    op.create_index('ix_job_requirements_job_imp', 'job_requirements', ['job_id', 'importance'])

    # ------------------------------------------------------------------ #
    # 3. job_skill_requirements — recreate with new schema                #
    # ------------------------------------------------------------------ #
    op.create_table(
        'job_skill_requirements',
        sa.Column('id', sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column('job_id', sa.Uuid(as_uuid=True),
                  sa.ForeignKey('job_descriptions.id', ondelete='CASCADE'),
                  nullable=False),
        sa.Column('requirement_id', sa.Uuid(as_uuid=True),
                  sa.ForeignKey('job_requirements.id', ondelete='SET NULL'),
                  nullable=True),
        sa.Column('skill_name', sa.String(length=255), nullable=False),
        sa.Column('normalized_skill', sa.String(length=255), nullable=False),
        sa.Column('category', sa.String(length=100), nullable=True),
        sa.Column('importance', sa.String(length=50), nullable=False, server_default='REQUIRED'),
        sa.Column('min_years', sa.Float(), nullable=True),
        sa.Column('confidence', sa.Float(), nullable=False, server_default='1.0'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_job_skill_requirements_job_id', 'job_skill_requirements', ['job_id'])
    op.create_index('ix_job_skill_requirements_requirement_id',
                    'job_skill_requirements', ['requirement_id'])
    op.create_index('ix_job_skill_requirements_normalized_skill',
                    'job_skill_requirements', ['normalized_skill'])

    # ------------------------------------------------------------------ #
    # 4. job_matches — recreate with new schema                           #
    # ------------------------------------------------------------------ #
    op.create_table(
        'job_matches',
        sa.Column('id', sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column('job_id', sa.Uuid(as_uuid=True),
                  sa.ForeignKey('job_descriptions.id', ondelete='CASCADE'),
                  nullable=False),
        sa.Column('user_id', sa.Uuid(as_uuid=True),
                  sa.ForeignKey('users.id', ondelete='CASCADE'),
                  nullable=False),
        sa.Column('profile_id', sa.Uuid(as_uuid=True),
                  sa.ForeignKey('profiles.id', ondelete='CASCADE'),
                  nullable=False),
        sa.Column('resume_version_id', sa.Uuid(as_uuid=True),
                  sa.ForeignKey('resume_versions.id', ondelete='SET NULL'),
                  nullable=True),
        sa.Column('target_type', sa.String(length=50), nullable=False, server_default='PROFILE'),
        sa.Column('overall_score', sa.Float(), nullable=False, server_default='0.0'),
        sa.Column('breakdown_scores', sa.JSON(), nullable=False, server_default='{}'),
        sa.Column('score_weights', sa.JSON(), nullable=False, server_default='{}'),
        sa.Column('status', sa.String(length=50), nullable=False, server_default='COMPLETED'),
        sa.Column('error_detail', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_job_matches_job_id', 'job_matches', ['job_id'])
    op.create_index('ix_job_matches_user_id', 'job_matches', ['user_id'])
    op.create_index('ix_job_matches_profile_id', 'job_matches', ['profile_id'])
    op.create_index('ix_job_matches_resume_version_id', 'job_matches', ['resume_version_id'])

    # ------------------------------------------------------------------ #
    # 5. job_match_items — recreate with new schema                       #
    # ------------------------------------------------------------------ #
    op.create_table(
        'job_match_items',
        sa.Column('id', sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column('job_match_id', sa.Uuid(as_uuid=True),
                  sa.ForeignKey('job_matches.id', ondelete='CASCADE'),
                  nullable=False),
        sa.Column('requirement_id', sa.Uuid(as_uuid=True),
                  sa.ForeignKey('job_requirements.id', ondelete='CASCADE'),
                  nullable=False),
        sa.Column('status', sa.String(length=50), nullable=False),
        sa.Column('score', sa.Float(), nullable=False, server_default='0.0'),
        sa.Column('matched_entity_type', sa.String(length=50), nullable=True),
        sa.Column('matched_entity_id', sa.String(length=255), nullable=True),
        sa.Column('matched_entity_name', sa.String(length=255), nullable=True),
        sa.Column('evidence_summary', sa.Text(), nullable=True),
        sa.Column('evidence_source', sa.String(length=50), nullable=True),
        sa.Column('explanation', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_job_match_items_job_match_id', 'job_match_items', ['job_match_id'])
    op.create_index('ix_job_match_items_match_status', 'job_match_items',
                    ['job_match_id', 'status'])


def downgrade() -> None:
    # job_match_items
    op.drop_index('ix_job_match_items_match_status', table_name='job_match_items')
    op.drop_index('ix_job_match_items_job_match_id', table_name='job_match_items')
    op.drop_table('job_match_items')

    # job_matches
    op.drop_index('ix_job_matches_resume_version_id', table_name='job_matches')
    op.drop_index('ix_job_matches_profile_id', table_name='job_matches')
    op.drop_index('ix_job_matches_user_id', table_name='job_matches')
    op.drop_index('ix_job_matches_job_id', table_name='job_matches')
    op.drop_table('job_matches')

    # job_skill_requirements
    op.drop_index('ix_job_skill_requirements_normalized_skill',
                  table_name='job_skill_requirements')
    op.drop_index('ix_job_skill_requirements_requirement_id',
                  table_name='job_skill_requirements')
    op.drop_index('ix_job_skill_requirements_job_id', table_name='job_skill_requirements')
    op.drop_table('job_skill_requirements')

    # job_requirements
    op.drop_index('ix_job_requirements_job_imp', table_name='job_requirements')
    op.drop_index('ix_job_requirements_job_cat', table_name='job_requirements')
    op.drop_index('ix_job_requirements_job_id', table_name='job_requirements')
    op.drop_table('job_requirements')

    # job_analyses — reverse column renames/changes
    op.drop_index('ix_job_analyses_job_id', table_name='job_analyses')
    op.drop_column('job_analyses', 'raw_analysis_json')
    op.drop_column('job_analyses', 'total_skills')
    op.drop_column('job_analyses', 'total_requirements')
    op.drop_column('job_analyses', 'summary')
    op.alter_column('job_analyses', 'job_id', new_column_name='job_description_id')
    op.add_column('job_analyses', sa.Column('role_summary', sa.Text(), nullable=True))
    op.add_column('job_analyses', sa.Column('seniority_level', sa.String(100), nullable=True))
    op.add_column('job_analyses',
                  sa.Column('years_experience_required', sa.Float(), nullable=True))
    op.add_column('job_analyses', sa.Column('domain', sa.String(100), nullable=True))
    op.add_column('job_analyses',
                  sa.Column('responsibilities_json', sa.JSON(), nullable=True))
    op.add_column('job_analyses',
                  sa.Column('qualifications_json', sa.JSON(), nullable=True))
    op.add_column('job_analyses', sa.Column('benefits_json', sa.JSON(), nullable=True))
    op.add_column('job_analyses', sa.Column('constraints_json', sa.JSON(), nullable=True))
    op.create_index('ix_job_analyses_job_description_id', 'job_analyses',
                    ['job_description_id'], unique=True)

    # Restore old job_requirements
    op.create_table(
        'job_requirements',
        sa.Column('id', sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column('job_description_id', sa.Uuid(as_uuid=True),
                  sa.ForeignKey('job_descriptions.id', ondelete='CASCADE'), nullable=False),
        sa.Column('requirement_type', sa.String(length=50), nullable=False),
        sa.Column('category', sa.String(length=50), nullable=False),
        sa.Column('text', sa.Text(), nullable=False),
        sa.Column('normalized_text', sa.Text(), nullable=True),
        sa.Column('weight', sa.Float(), nullable=False, server_default='1.0'),
        sa.Column('order_index', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_job_requirements_job_description_id',
                    'job_requirements', ['job_description_id'])
    op.create_index('ix_job_requirements_category', 'job_requirements', ['category'])
    op.create_index('ix_job_requirements_requirement_type',
                    'job_requirements', ['requirement_type'])

    # Restore old job_skill_requirements
    op.create_table(
        'job_skill_requirements',
        sa.Column('id', sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column('job_description_id', sa.Uuid(as_uuid=True),
                  sa.ForeignKey('job_descriptions.id', ondelete='CASCADE'), nullable=False),
        sa.Column('job_requirement_id', sa.Uuid(as_uuid=True),
                  sa.ForeignKey('job_requirements.id', ondelete='SET NULL'), nullable=True),
        sa.Column('skill_name', sa.String(length=100), nullable=False),
        sa.Column('normalized_name', sa.String(length=100), nullable=False),
        sa.Column('skill_category', sa.String(length=50), nullable=True),
        sa.Column('requirement_type', sa.String(length=50), nullable=False,
                  server_default='REQUIRED'),
        sa.Column('min_years_experience', sa.Float(), nullable=True),
        sa.Column('weight', sa.Float(), nullable=False, server_default='1.0'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_job_skill_requirements_job_description_id',
                    'job_skill_requirements', ['job_description_id'])
    op.create_index('ix_job_skill_requirements_normalized_name',
                    'job_skill_requirements', ['normalized_name'])

    # Restore old job_matches
    op.create_table(
        'job_matches',
        sa.Column('id', sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column('job_description_id', sa.Uuid(as_uuid=True),
                  sa.ForeignKey('job_descriptions.id', ondelete='CASCADE'), nullable=False),
        sa.Column('resume_version_id', sa.Uuid(as_uuid=True),
                  sa.ForeignKey('resume_versions.id', ondelete='CASCADE'), nullable=False),
        sa.Column('overall_score', sa.Float(), nullable=False),
        sa.Column('required_skills_score', sa.Float(), nullable=False),
        sa.Column('preferred_skills_score', sa.Float(), nullable=False),
        sa.Column('experience_score', sa.Float(), nullable=False),
        sa.Column('project_score', sa.Float(), nullable=False),
        sa.Column('semantic_score', sa.Float(), nullable=False),
        sa.Column('breakdown_json', sa.JSON(), nullable=True),
        sa.Column('matched_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('missing_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('partial_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('status', sa.String(length=50), nullable=False, server_default='COMPLETED'),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_job_matches_job_description_id', 'job_matches', ['job_description_id'])
    op.create_index('ix_job_matches_resume_version_id', 'job_matches', ['resume_version_id'])

    # Restore old job_match_items
    op.create_table(
        'job_match_items',
        sa.Column('id', sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column('job_match_id', sa.Uuid(as_uuid=True),
                  sa.ForeignKey('job_matches.id', ondelete='CASCADE'), nullable=False),
        sa.Column('job_requirement_id', sa.Uuid(as_uuid=True),
                  sa.ForeignKey('job_requirements.id', ondelete='SET NULL'), nullable=True),
        sa.Column('status', sa.String(length=50), nullable=False),
        sa.Column('score', sa.Float(), nullable=False, server_default='0.0'),
        sa.Column('evidence_text', sa.Text(), nullable=True),
        sa.Column('candidate_source', sa.String(length=100), nullable=True),
        sa.Column('candidate_source_id', sa.Uuid(as_uuid=True), nullable=True),
        sa.Column('explanation', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_job_match_items_job_match_id', 'job_match_items', ['job_match_id'])

