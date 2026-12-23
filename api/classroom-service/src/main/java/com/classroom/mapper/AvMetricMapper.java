package com.classroom.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.classroom.entity.AvMetric;
import org.apache.ibatis.annotations.Mapper;

/** 性能采样只做批量插入与条件分页查询，不需要自定义 XML。 */
@Mapper
public interface AvMetricMapper extends BaseMapper<AvMetric> {
}
